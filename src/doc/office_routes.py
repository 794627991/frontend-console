# -*- coding: utf-8 -*-
"""Office 预览与 OnlyOffice Document Server 的路由组（积木 2.0 批 3 从组装根
server.py 下沉回本域）。本模块只有路由与其私有辅助（COM 转换、DS 探测/JWT），
原文逐字搬运，不改行为不改文案。蓝图不设 url_prefix，URL 与下沉前一致。

- /api/office/read        Office/图片查看器读文件（含 .doc/.ppt 旧格式 COM 转换、aspdf 导出）
- /api/office/ds/config   OnlyOffice 编辑器配置（探测 DS → 文档配置 + JWT）
- /api/office/ds/callback OnlyOffice 保存回调（DS 回传新文件写回本地）
"""
import os
import subprocess

from flask import Blueprint, jsonify, request

office_bp = Blueprint("office", __name__)

_office_convert_cache = {}   # 源路径 mtime → 转换后路径（同文件不重复转）

def _office_convert_legacy(path, ext):
    """.doc/.ppt 旧格式 → .docx/.pptx（Word/PowerPoint COM 自动转换）。
    转换结果缓存在 %TEMP%/office_conv/（按源文件 mtime 失效）。
    需要 Office 已安装；未安装返回 None 由调用方提示。"""
    import subprocess, tempfile
    key = os.path.abspath(path).lower() + ":" + str(os.path.getmtime(path))
    if key in _office_convert_cache:
        cached = _office_convert_cache[key]
        if os.path.isfile(cached):
            return cached
    conv_dir = os.path.join(tempfile.gettempdir(), "office_conv")
    os.makedirs(conv_dir, exist_ok=True)
    # 同名不同目录会缓存碰撞（打开 A 显示 B 的 PDF，实锤过）：
    # 文件名加全路径哈希前缀，碰撞面消除
    import hashlib as _hl
    _tag = _hl.md5(os.path.abspath(path).lower().encode("utf-8")).hexdigest()[:10]
    dst = os.path.join(conv_dir, _tag + "_" + os.path.splitext(os.path.basename(path))[0] + ext + "x")
    if os.path.isfile(dst):
        _office_convert_cache[key] = dst
        return dst
    app_name = "Word.Application" if ext == "doc" else "PowerPoint.Application"
    fmt = 16 if ext == "doc" else 24   # 16=wdFormatXMLDocument, 24=ppSaveAsOpenXMLPresentation
    _p = path.replace("'", "''")   # H2：PS 单引号转义（RCE 防注入）
    _d = dst.replace("'", "''")
    ps_script = (
        f"$app = New-Object -ComObject {app_name}; "
        f"$app.Visible = $false; "
        f"$doc = $app.Documents.Open('{_p}'); "
        f"$doc.SaveAs([ref]'{_d}', [ref]{fmt}); "
        f"$doc.Close(); $app.Quit()"
    ) if ext == "doc" else (
        f"$app = New-Object -ComObject {app_name}; "
        f"$app.Visible = $false; "
        f"$pres = $app.Presentations.Open('{_p}'); "
        f"$pres.SaveAs('{_d}', {fmt}); "
        f"$pres.Close(); $app.Quit()"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True, timeout=30, creationflags=0x08000000)
        if r.returncode == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 0:
            _office_convert_cache[key] = dst
            return dst
    except Exception:
        pass
    return None

_office_pdf_cache = {}

# `/api/office/write` 已删除。
# 它是自研 xlsx 编辑网格的保存端点；那套网格整体退役（改用
# 只读 wasm 引擎）、定调「默认打开一律只读，唯一编辑途径是 OnlyOffice」
# 之后，前端调用点随之消失（office-viewer.js 里只剩一行说明性注释）。
# 留着的代价是一个**能任意覆写 xlsx/xls/csv/docx 的无鉴权 POST 端点**——
# 只查扩展名与设备名，没有路径根校验。工具里已经没有「自己写回文档」这
# 条产品路径了，删掉比留着安全。别再按「万一以后要用」加回来。

def _office_topdf(path):
    """全功能 Office：Word/PowerPoint COM 导出 PDF（保真查看的唯一靠谱链）——
    PPT 纯前端渲染库不成熟（用户实锤全打不开），转 PDF 后走前端 PDF Pro 引擎
    （虚拟化/搜索/缩放/翻页全都有）。缓存按 mtime 失效，同 _office_convert。"""
    import subprocess, tempfile
    key = os.path.abspath(path).lower() + ":pdf:" + str(os.path.getmtime(path))
    if key in _office_pdf_cache:
        cached = _office_pdf_cache[key]
        if os.path.isfile(cached):
            return cached
    conv_dir = os.path.join(tempfile.gettempdir(), "office_conv")
    os.makedirs(conv_dir, exist_ok=True)
    import hashlib as _hl   # M2 同款：路径哈希前缀防同名碰撞
    _tag = _hl.md5(os.path.abspath(path).lower().encode("utf-8")).hexdigest()[:10]
    dst = os.path.join(conv_dir, _tag + "_" + os.path.splitext(os.path.basename(path))[0] + ".pdf")
    is_word = os.path.splitext(path)[1].lower().lstrip(".") in ("doc", "docx")
    app_name = "Word.Application" if is_word else "PowerPoint.Application"
    fmt = 17 if is_word else 32   # wdFormatPDF / ppSaveAsPDF
    _p = path.replace("'", "''")   # H2：PS 单引号转义（RCE 防注入）
    _d = dst.replace("'", "''")
    if is_word:
        ps = (f"$app = New-Object -ComObject {app_name}; $app.Visible = $false; "
              f"$doc = $app.Documents.Open('{_p}'); $doc.SaveAs([ref]'{_d}', [ref]{fmt}); "
              f"$doc.Close(); $app.Quit()")
    else:
        ps = (f"$app = New-Object -ComObject {app_name}; $app.Visible = $false; "
              f"$pres = $app.Presentations.Open('{_p}', $true, $false, $false); "
              f"$pres.SaveAs('{_d}', {fmt}); $pres.Close(); $app.Quit()")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, timeout=60, creationflags=0x08000000)
        if r.returncode == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 0:
            _office_pdf_cache[key] = dst
            return dst
    except Exception:
        pass
    return None

# ================= OnlyOffice Document Server 集成 =================
# 用户令"允许大依赖，要全功能编辑"——docx/xlsx/pptx 的真·全功能编辑（Office 级
# 保真、协同格式兼容）只有 OnlyOffice DS 可达。本机安装桌面版 DS（免费）后自动
# 探测启用；未装则前端按钮给安装指引（现有预览/编辑链照常可用）。

_DS_CANDIDATES = ["http://localhost:80", "http://localhost:8080", "http://127.0.0.1:80", "http://localhost:8888"]

def _ds_probe():
    """探测本机 Document Server（/healthcheck，1s 超时）。返回可用基址或 None。"""
    import urllib.request
    for base in _DS_CANDIDATES:
        try:
            req = urllib.request.Request(base + "/healthcheck", method="GET")
            with urllib.request.urlopen(req, timeout=1) as r:
                if r.status == 200:
                    return base
        except Exception:
            continue
    return None

def _ds_jwt_secret():
    """尝试读 DS local.json 的 JWT secret（v7.2+ 默认开 JWT；读不到返回 None
    ——前端配置将不带签名，需用户在 DS 配置关校验或复制 secret 到 config）。"""
    import json as _json
    for pth in (
        "C:/Program Files/ONLYOFFICE/DocumentServer/config/local.json",
        "C:/Program Files (x86)/ONLYOFFICE/DocumentServer/config/local.json",
    ):
        try:
            # utf-8-sig：PowerShell Set-Content -Encoding UTF8 写 BOM——
            # utf-8 裸读抛 JSONDecodeError → secret 永远读不到 → 误报 jwt_hint（实锤）
            with open(pth, "r", encoding="utf-8-sig") as f:
                cfg = _json.load(f)
            return (cfg.get("services", {}).get("CoAuthoring", {})
                      .get("secret", {}).get("inbox", {}).get("string")
                    or cfg.get("services", {}).get("CoAuthoring", {})
                      .get("secret", {}).get("session", {}).get("string"))
        except Exception:
            continue
    return None

def _jwt_hs256(payload, secret):
    """自包含 HS256 JWT（无第三方依赖；DS 校验用）。"""
    import base64, hashlib, hmac as _hmac, json as _json, time
    def b64u(b):
        return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    header = b64u(_json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = b64u(_json.dumps({**payload, "iat": int(time.time())}).encode())
    sig = b64u(_hmac.new(secret.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest())
    return f"{header}.{body}.{sig}"

def _quote_url(u):
    from urllib.parse import quote
    return quote(u)

@office_bp.route("/api/office/ds/config")
def api_office_ds_config():
    """生成 OnlyOffice 编辑器配置（探测 DS → 文档配置 + JWT）。"""
    from src.app_state import reject_win_devpath
    q = request.args.get("path", "") or request.args.get("q", "")
    if reject_win_devpath(q) or not os.path.isabs(q) or not os.path.isfile(q):
        return jsonify({"ok": False, "err": "文件不存在"}), 400
    base = _ds_probe()
    if not base:
        return jsonify({"ok": False, "err": "未检测到 OnlyOffice Document Server",
                        "install_hint": "安装免费桌面版后重启工具：https://www.onlyoffice.com/zh/download-docs.aspx#docs-community （选 Document Server for Windows）"})
    ext = os.path.splitext(q)[1].lower().lstrip(".")
    doc_type = {"docx": "word", "doc": "word", "xlsx": "cell", "xls": "cell",
                "pptx": "slide", "ppt": "slide", "csv": "cell"}.get(ext)
    if not doc_type:
        return jsonify({"ok": False, "err": f"OnlyOffice 不支持 .{ext}"}), 400
    host = request.host_url.rstrip("/")
    # key 必须是安全短串（字母数字-_)：含中文/
    # 盘符/冒号，DS 把 key 用作 doc 服务路由 shardkey，特殊字符直接 400（用户
    # 实锤全打不开：ws/polling 全 400）。改 md5(路径+mtime+size) 哈希
    import hashlib
    key = hashlib.md5(f"{os.path.abspath(q).lower()}:{os.path.getmtime(q)}:{os.path.getsize(q)}".encode("utf-8")).hexdigest()[:20]
    cfg = {
        "documentType": doc_type,
        "document": {
            "fileType": ext,
            "key": key,
            "title": os.path.basename(q),
            "url": host + "/api/office/read?path=" + _quote_url(q),
            "permissions": {"edit": True, "download": True, "print": True},
        },
        "editorConfig": {
            "lang": "zh-CN",
            "mode": "edit",
            "callbackUrl": host + "/api/office/ds/callback?path=" + _quote_url(q),
            "user": {"id": "local", "name": "本机"},
        },
        "type": "desktop",
    }
    secret = _ds_jwt_secret()
    if secret:
        cfg["token"] = _jwt_hs256(cfg, secret)
        return jsonify({"ok": True, "dsUrl": base, "config": cfg, "jwt": True})
    return jsonify({"ok": True, "dsUrl": base, "config": cfg, "jwt": False,
                    "jwt_hint": "未读到 DS 的 JWT secret——若打开报错(token)，在 DS 的 local.json 里关掉 JWT 校验（services.CoAuthoring.token.enable.browser/inbox/outbox=false）后重启 DS"})

@office_bp.route("/api/office/ds/callback", methods=["POST"])
def api_office_ds_callback():
    """OnlyOffice 保存回调：status=2(编辑完成)/6(强制保存) 时从 DS 的 url 拉新文件写回。"""
    from src import app_state as _st
    from src.app_state import reject_win_devpath
    import urllib.request, shutil
    from urllib.parse import urlparse
    q = request.args.get("path", "") or request.args.get("q", "")
    if reject_win_devpath(q) or not os.path.isfile(q):
        return jsonify({"error": 1}), 400
    # 本端点无鉴权，可被任意本地页面 POST——
    # ① 扩展名白名单，与编辑器配置（api_office_ds_config）认的那几种一致，此前 canary.txt
    #    任意文件可被覆写。查看用的宏启用 / 模板变体不在里面，也不许加：这个端点会覆写
    #    文件，白名单不跟着查看的那一份扩大
    # ② url 必须 http(s)：urlretrieve 收 file:// 即任意本地文件读取→覆写目标
    _ext = os.path.splitext(q)[1].lower().lstrip(".")
    if _ext not in ("docx", "doc", "xlsx", "xls", "csv", "pptx", "ppt"):
        return jsonify({"error": 1}), 400
    try:
        j = request.get_json(force=True) or {}
        if j.get("status") in (2, 6) and j.get("url"):
            u = j["url"]
            pu = urlparse(u)
            if pu.scheme not in ("http", "https") or not pu.netloc:
                return jsonify({"error": 1}), 400
            tmp = q + ".dsdown"
            urllib.request.urlretrieve(u, tmp)
            if os.path.isfile(tmp) and os.path.getsize(tmp) > 0:
                bak = q + ".bak"
                if not os.path.isfile(bak):
                    shutil.copy2(q, bak)
                # 刚拉下来的文件可能正被安全软件扫描：带上界等。这里一失败用户在
                # OnlyOffice 里的编辑就没写回本地文件（那边有、这边没有）
                _st.replace_retry(tmp, q, budget=_st.REPLACE_WAIT)
        return jsonify({"error": 0})
    except Exception:
        return jsonify({"error": 1})

@office_bp.route("/api/office/read")
def api_office_read():
    """面板读文件，返回原始字节。q=绝对路径。Office 四种（pptx 另有 aspdf 导出 PDF 的
    支路）、.doc / .ppt 旧格式（COM 转换后返回）、图片、md / txt / json 都走这里。
    校验只有三样：绝对路径且是文件、Windows 保留设备名、按分支写死的扩展名白名单与
    体积上限。**无鉴权，也不限目录**：能向本端口发请求的本地页面都读得到白名单里任意
    路径的文件——改下面的白名单之前先想清楚这一条。"""
    from src.app_state import reject_win_devpath
    q = request.args.get("path", "") or request.args.get("q", "")
    if reject_win_devpath(q):
        return jsonify({"ok": False, "err": "路径包含 Windows 保留设备名"}), 400
    if not os.path.isabs(q) or not os.path.isfile(q):
        return jsonify({"ok": False, "err": "文件不存在"}), 400
    _ext = os.path.splitext(q)[1].lower().lstrip(".")
    # ?aspdf=1 → COM 导出 PDF（pptx/ppt/docx/doc）——PPT 打开的
    # 唯一保真链，docx 也可走（打印/严格版式场景）
    if request.args.get("aspdf") and _ext in ("pptx", "ppt", "docx", "doc"):
        pdf = _office_topdf(q)
        if not pdf:
            return jsonify({"ok": False, "err": "PDF 导出失败（需要安装 Office；PowerPoint/Word 会后台启动转换）"}), 400
        with open(pdf, "rb") as f:
            return f.read(), 200, {"Content-Type": "application/pdf"}
    # .doc/.ppt 旧格式支持——服务端 Word COM 自动转 .docx 后交给前端渲染
    if _ext in ("doc", "ppt"):
        try:
            converted = _office_convert_legacy(q, _ext)
            if converted:
                with open(converted, "rb") as f:
                    return f.read(), 200, {"Content-Type": "application/octet-stream"}
            return jsonify({"ok": False, "err": f"转换失败（需要安装 Word/PowerPoint 或手动另存为 .{_ext}x）"}), 400
        except Exception as e:
            return jsonify({"ok": False, "err": f"旧格式转换失败: {e}"}), 400
    # 图片也走文档预览。
    # 图片不需要任何转换，直通返回字节即可——放在旧格式转换之后、
    # 常规白名单之前，避免走下面那段 office 专用的分支。
    if _ext in ("png", "jpg", "jpeg", "gif", "webp", "bmp", "ico", "svg"):
        try:
            size = os.path.getsize(q)
            if size > 200 * 1024 * 1024:
                return jsonify({"ok": False, "err": "图片超过 200MB"}), 400
            with open(q, "rb") as f:
                return f.read(), 200, {"Content-Type": "application/octet-stream"}
        except OSError as e:
            return jsonify({"ok": False, "err": "读取失败: %s" % e}), 400
    # 用户令：md / txt / json 也进文档面板（AI 在工具内产出最多的就是 md，
    # 面板却整类不认）。文本类单独一道上限（doc_store.MAX_TEXT_BYTES——AI 的读取索引
    # 只收 8MiB 以内的分页文本，再大的面板显示了也读不全；markdown-it 渲染大文本还会把
    # 主线程卡住）。打开链路那一侧（doc_store.validate_path）引的是同一个常量：这里放宽
    # 到那边之上，8MB 以上的文件就会「校验通过、面板读不出来」。
    # 安全面：**本端点无鉴权**。能向本端口发请求的本地页面原本就能读白名单里任意路径的
    # docx / pdf；放行 txt / json 不新增攻击路径的类别，只是可读的扩展名多了三种——
    # .json 里常有凭据，改这份名单前先想清楚这一点。
    if _ext in ("md", "txt", "json"):
        from src.doc.doc_store import MAX_TEXT_BYTES
        try:
            if os.path.getsize(q) > MAX_TEXT_BYTES:
                return jsonify({"ok": False, "err": "文本文件超过 8MB 上限，请用编辑器打开"}), 400
            with open(q, "rb") as f:
                return f.read(), 200, {"Content-Type": "application/octet-stream"}
        except OSError as e:
            return jsonify({"ok": False, "err": "读取失败: %s" % e}), 400
    # 宏启用 / 模板 / 放映的变体与基础格式同构，前端走同一条只读渲染链（用户拍板「允许打开xlsm
    # 以及其他类似的拓展文件」）。只有这一条读文件的分支认它们：COM 转 PDF 与 OnlyOffice
    # 编辑写回不认——不让 Word / PowerPoint 的自动化去打开带宏的文件，也不扩大那个无鉴权
    # 就能覆写文件的白名单。二进制的 .xlsb 引擎读不了，不在里面
    if _ext not in ("docx", "pdf", "xlsx", "xls", "csv", "pptx",
                    "docm", "dotx", "dotm", "xlsm", "xltx", "xltm",
                    "pptm", "potx", "potm", "ppsx", "ppsm"):
        return jsonify({"ok": False, "err": f"不支持的文件类型: .{_ext}"}), 400
    try:
        size = os.path.getsize(q)
        if size > 100 * 1024 * 1024:
            return jsonify({"ok": False, "err": "文件过大（>100MB 上限）"}), 400
        with open(q, "rb") as f:
            return f.read(), 200, {"Content-Type": "application/octet-stream"}
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500
