# -*- coding: utf-8 -*-
"""文本编辑器后端（Flask Blueprint 路由 /api/ed/*）。
管理工具目录下 files/ 中的文件：新建/读取/保存/另存为/重命名/删除。
文件类型：.note（Editor.js 块笔记，JSON）与 .txt（纯文本）统一走同一套
I/O——后端不解析内容，格式由前端负责；图片上传存 files/images/。
设计取舍（调研 Editor.js/Monaco/Notepad++ 后）：
- 引擎：.note 用 Editor.js（块式编辑，可贴图/表格/清单，类 OneNote），
  纯文本用 textarea + 原生 undo，均零构建 vendor 化接入
- 脏状态在前端（* 标记），后端只管文件 I/O；UTF-8 统一编码
- 路径安全：只允许访问 files/ 目录内（防 ../ 穿越）
"""
import os, re, time, binascii, shutil
from flask import Blueprint, request, jsonify

from src.app_state import BASE_DIR, DATA_DIR

edit_bp = Blueprint("editor", __name__)

# 编辑器文件根目录：数据目录/files（默认 D:\前端控制台\files，随数据目录迁移走）
FILES_DIR = os.path.join(DATA_DIR, "files")
# 图片目录：files/images（.note 粘贴/上传的图片落这里，笔记里存相对路径 images/xxx.png）
IMAGES_DIR = os.path.join(FILES_DIR, "images")
# 保存 / 改名换名撞上安全软件扫描（刚写完的 tmp 正被扫）时的等待上界（秒）。刻意比
# 配置写回的 8 秒短：目标文件被用户用别的程序长期打开时，等多久都存不上，请求线程
# 里应该尽快报错，而不是让界面卡住
_SAVE_WAIT = 2.0

# 文件名合法规则：禁路径分隔符与控制字符（目录切换交给未来的文件夹功能）
_NAME_RE = re.compile(r'^[^\\/:*?"<>|\x00-\x1f]{1,120}$')

# 允许的图片扩展名（粘贴上传只收这几类，Content 校验防止伪装脚本）
_IMG_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}


# 旧版本笔记在 BASE_DIR/files（工具目录）——启动时自动搬进数据目录 files/
# （同名不覆盖），搬动了才清旧目录，失败不阻塞启动、旧位置数据仍在，
# 绝不静默丢。
def _migrate_legacy_files():
    legacy = os.path.join(BASE_DIR, "files")
    if os.path.normpath(legacy) == os.path.normpath(FILES_DIR) or not os.path.isdir(legacy):
        return
    try:
        os.makedirs(FILES_DIR, exist_ok=True)
        moved = 0
        for fn in os.listdir(legacy):
            src = os.path.join(legacy, fn)
            dst = os.path.join(FILES_DIR, fn)
            if os.path.exists(dst):
                continue   # 新位置已有同名文件（用户已手动处理过）不覆盖
            if os.path.isfile(src):
                shutil.copy2(src, dst)
                moved += 1
            elif os.path.isdir(src):   # images/ 子目录
                shutil.copytree(src, dst, dirs_exist_ok=True)
                moved += 1
        if moved:
            shutil.rmtree(legacy, ignore_errors=True)
    except Exception:
        pass    # 迁移失败不阻塞启动，旧位置数据仍在

_migrate_legacy_files()


def _ensure_dir():
    os.makedirs(FILES_DIR, exist_ok=True)


def _safe_path(name):
    """把文件名解析为 files/ 内的绝对路径。非法名或穿越尝试返回 None。
    允许外部绝对路径（打开 files 外的文件）由调用方单独校验，这里只管站内。"""
    if not _NAME_RE.match(name or ""):
        return None
    # _NAME_RE 放行 "con.txt" 等设备名——open(tmp) 内容
    # 静默丢弃+replace 失败=500。站内名与外部路径同一防线
    from src.app_state import reject_win_devpath
    if reject_win_devpath(name):
        return None
    p = os.path.normpath(os.path.join(FILES_DIR, name))
    if not os.path.realpath(p).startswith(os.path.realpath(FILES_DIR) + os.sep):
        return None  # 穿越尝试（. 不会被 _NAME_RE 放行，双保险）
    return p


def _unique_name(base="新建笔记", ext=".note"):
    """生成不冲突的默认文件名：新建笔记.note / 新建笔记2.note / ...
    （供另存为/保存默认名提示用；新建草稿本身不落盘）"""
    _ensure_dir()
    candidate = base + ext
    n = 2
    while os.path.exists(os.path.join(FILES_DIR, candidate)):
        candidate = f"{base}{n}{ext}"
        n += 1
    return candidate


@edit_bp.route("/api/ed/default_name")
def ed_default_name():
    """生成一个不冲突的默认文件名（草稿首次保存/另存为时的输入框预填值）。
    ext 参数可选 .note/.txt，默认 .note（块笔记）。"""
    ext = request.args.get("ext", ".note")
    if ext not in (".note", ".txt"):
        ext = ".note"
    return jsonify({"ok": True, "name": _unique_name(ext=ext)})


def _read_text(path, max_bytes=30 * 1024 * 1024, enc=None):
    """读文本文件。超限拒绝（30MB 上限——前端 >30MB 已强制走阅读器，
    20~30MB 用户在弹窗里明确选了编辑器才到这里，Monaco 还能扛）。
    enc 指定编码（编辑器编码下拉手动切）时 strict 解码——选错编码直接报错，
    不 replace 产出 U+FFFD 乱码（固化的 FFFD 保存后原字节不可逆丢失）。
    自动探测：utf-8-sig → GB18030 回退（Windows ANSI 中文主流，BSP 常见，
    GBK 超集，能完整解码无 FFFD 才采纳）→ errors=replace 保底。
    编码管线三规：
    - newline='' 保留 \\r\\n 原样（universal newlines 会把 CRLF 读成 LF，
      保存后整文件 EOL 被改写，git diff 爆红/.reg 解析失败）
    - 探测并回显 has_bom（utf-8-sig 读掉 BOM 后保存不回补，.ps1/.csv 杀手）
    - UTF-16/32 BOM 直接拒（utf-8 解码器对 UTF-16LE 会"成功"产出 NUL
      混杂乱码——保存即报废原文件）
    返回 (text, err, used_enc, has_bom)。"""
    size = os.path.getsize(path)
    if size > max_bytes:
        return None, f"文件过大（{size/1024/1024:.1f}MB > 30MB 上限）", None, False
    try:
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError as e:
        return None, str(e), None, False
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return None, "UTF-16 文件不支持文本编辑（请用十六进制查看器打开）", None, False
    if head[:4] in (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"):
        return None, "UTF-32 文件不支持文本编辑（请用十六进制查看器打开）", None, False
    has_bom = head.startswith(b"\xef\xbb\xbf")
    if enc:
        try:
            # GB2312 在 Python 无独立 codec（gb2312 即 gbk 别名子集），统一升 gb18030 兼容最广
            real = "gb18030" if enc.lower() in ("gb2312", "gbk", "gb18030") else enc.lower()
            with open(path, "r", encoding=real, errors="strict", newline="") as f:
                return f.read(), None, real, has_bom
        except UnicodeDecodeError as e:
            return None, f"按 {real} 解码失败（选错编码？）：{e}", None, False
        except (LookupError, OSError) as e:
            return None, f"编码无效：{e}", None, False
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        try:
            return f.read(), None, "utf-8-sig", has_bom
        except UnicodeDecodeError:
            pass
    # GB18030 回退：能完整解码（无替换符）才信任——GBK 误读 utf-8 文件
    # 也会"成功"但出乱码，无 FFFD 是采纳的必要条件
    try:
        with open(path, "r", encoding="gb18030", errors="strict", newline="") as f:
            t = f.read()
        if "\ufffd" not in t:
            return t, None, "gb18030", has_bom
    except (UnicodeDecodeError, ValueError):
        pass
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as f2:
        return f2.read(), None, "utf-8(replace)", has_bom


# ---- 外部文件（拖入的任意文本文件）可编辑支持 ----
# 仅放行文本类后缀（白名单），防止把 exe/zip 等二进制灌进编辑器。
_EXT_TEXT = {
    ".txt", ".note", ".md", ".json", ".log", ".csv", ".ini", ".cfg", ".conf", ".yaml", ".yml",
    ".c", ".h", ".cpp", ".hpp", ".py", ".bat", ".cmd", ".sh", ".ps1", ".js", ".ts",
    ".html", ".css", ".xml", ".sql", ".dts", ".dtsi", ".mak", ".mk", ".makefile",
    ".s", ".lds", ".ko", ".rul", ".te", ".fc", "readme", "makefile",
    # 白名单是手列的，不是有意排除——发现缺常用文本后缀尽管补
    ".pyw", ".pyi", ".cc", ".cxx", ".hh", ".hxx", ".java", ".kt", ".kts", ".rs", ".go",
    ".rb", ".php", ".pl", ".lua", ".tcl", ".awk", ".r", ".jl", ".nim", ".zig",
    ".m", ".mm", ".cs", ".vb", ".fs", ".fsx", ".scala", ".groovy", ".swift", ".dart",
    ".v", ".sv", ".svh", ".vhd", ".vhdl", ".asm", ".sln", ".props", ".targets",
    ".gradle", ".properties", ".toml", ".proto", ".tf", ".tfvars",
    ".graphql", ".gql", ".ipynb", ".nix",
    ".editorconfig", ".gitignore", ".gitattributes", ".npmrc",
    ".bashrc", ".zshrc", ".profile", "dockerfile", ".dockerignore",
}
def _ext_of(p):
    # 特殊无后缀文件名（makefile/readme 等）整名匹配
    low = os.path.basename(p).lower()
    dot = low.rfind(".")
    ext = low[dot:] if dot > 0 else low
    return ext

def _safe_ext_path(path, force=False):
    """校验外部绝对路径：必须是文本后缀白名单内的已存在文件。通过返回绝对路径。
    force=True（用户在打开方式弹窗明确选了编辑器）：后缀不在白名单、内容
    处在歧义区（mixed）、或内容像二进制但后缀不是结构文件，都放行——用户
    说了算（用户定调：至少用户能选，不能强制只给一种打开方式）。
    唯一硬拒的是 _EXT_BIN 里的结构文件：编辑器把它写成文本等于毁文件，
    这不是「打开方式」的范畴。
    白名单分支同样做内容判定：认识的后缀若跳过探测，无 BOM 的 UTF-16 .txt
    会被 utf-8 解码器"成功"读成 NUL 混杂乱码，保存即报废原文件。"""
    if not path or len(path) < 3 or ":" not in path and not path.startswith("\\\\"):
        return None
    from src.app_state import reject_win_devpath
    if reject_win_devpath(path):   # CON 等设备名 open() 永久阻塞 worker 线程
        return None
    p = os.path.abspath(path)
    if not os.path.isfile(p):
        return None
    kind = _text_kind(p)
    if kind == "binary":
        # 结构文件（.exe/.zip/.png…）一律拒——编码成文本保存必坏，那不是
        # 打开方式问题而是把文件毁了。但「内容看着像二进制」的普通文件
        # （后缀不在 _EXT_BIN）在用户明确选了编辑器时放行：可能是编码特殊/
        # 被截断的文本，用户有权自己判断（用户定调「至少用户能选」）。
        if _ext_of(path) in _EXT_BIN:
            return None
        return p if force else None
    if kind == "mixed":
        return p if force else None
    if _ext_of(path) not in _EXT_TEXT and not force:
        return None
    return p


# 明确的二进制后缀：即使内容碰巧接近纯文本（短 zip / 小图标 / 已压缩数据）
# 也不该灌进文本编辑器——保存会破坏结构。只塞进编辑器，不涉及安全。
_EXT_BIN = {
    ".exe", ".dll", ".sys", ".ocx", ".lib", ".obj", ".o", ".a", ".so", ".bin",
    ".zip", ".7z", ".rar", ".gz", ".tgz", ".bz2", ".xz", ".cab", ".msi", ".iso",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".tif", ".tiff",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    # 宏启用 / 模板 / 放映的变体：查看器认它们（只读），编辑器照样拒写——这些也是 zip 包，
    # 写成文本一样毁文件
    ".docm", ".dotx", ".dotm", ".xlsm", ".xltx", ".xltm",
    ".pptm", ".potx", ".potm", ".ppsx", ".ppsm",
    ".mp3", ".mp4", ".avi", ".mkv", ".wav", ".flac",
    ".pyc", ".pyd", ".class", ".jar", ".woff", ".woff2", ".ttf", ".otf",
    ".fcpk", ".db", ".sqlite", ".dat",
}


def _text_kind(path, probe=32768):
    """文本程度分级：'text' | 'mixed' | 'binary'。

    用户定调：判到少量二进制字符、大量可识别字符 → 正常打开；大量二进制、
    少量可识别 → **让用户选**，不能强制只给一种打开方式。

      后缀在 _EXT_BIN         → 'binary'（结构文件，编辑器保存必坏）
      可读占比 < 25%          → 'binary'（termbin 抓的压缩包、图片等）
      25% <= 可读占比 < 90%   → 'mixed' （歧义区：交给用户选）
      可读占比 >= 90%         → 'text'  （串口日志的零星坏字节落这一档）
    """
    if _ext_of(str(path)) in _EXT_BIN:
        return "binary"
    try:
        with open(path, "rb") as f:
            b = f.read(probe)
    except OSError:
        return "binary"
    if not b:
        return "text"
    ok = sum(1 for c in b if c in (9, 10, 13) or 0x20 <= c <= 0x7E or c >= 0x80)
    ratio = ok / len(b)
    if ratio >= 0.90:
        return "text"
    if ratio >= 0.25:
        return "mixed"
    return "binary"


def _looks_binary(path, probe=32768):
    """是不是二进制文件（= _text_kind 判定为 binary）。

    别用「开头 8KB 含 \\x00 即二进制」（git 同款）判据：串口抓的 BSP 启动
    日志带零星 NUL（采集链路偶发丢字节），实测一份 121KB 的启动日志只有
    661 个 NUL（0.54%），除此之外全是可读文本——按 NUL 判会整文件误杀。
    按 _text_kind 的可读占比三档判。这里只回答「binary 吗」；
    需要区分「歧义区」的调用方请直接用 _text_kind。

    实测区分度：串口日志 99.4% / rg.exe 59% / ctags.exe 70%。只看前 32KB。

    注意 UTF-16/32 仍由 _read_text 的 BOM 分支拒绝——那里判的是编码能否
    正确往返，与这里「是不是给人看的文本」是两回事。
    """
    return _text_kind(path, probe) == "binary"


@edit_bp.route("/api/ed/list")
def ed_list():
    """列出 files/ 下可编辑文本文件（按修改时间倒序）。"""
    _ensure_dir()
    items = []
    for fn in os.listdir(FILES_DIR):
        p = os.path.join(FILES_DIR, fn)
        if not os.path.isfile(p):
            continue
        st = os.stat(p)
        items.append({"name": fn, "size": st.st_size, "mtime": int(st.st_mtime)})
    items.sort(key=lambda x: -x["mtime"])
    return jsonify({"ok": True, "files": items, "dir": FILES_DIR})


@edit_bp.route("/api/ed/open")
def ed_open():
    """读文件内容：name=files/ 内文件名；path=外部绝对路径（拖入文件，白名单后缀）。
    enc=编码（编码切换下拉传入：utf-8/gb2312/gbk/gb18030/big5/latin-1…，
    不传走自动探测）。回显 used_enc 供前端显示"当前编码"。"""
    enc = (request.args.get("enc") or "").strip() or None
    # 外部绝对路径分支（拖入的任意文本文件）
    ext_path = request.args.get("path", "")
    force = request.args.get("force") == "1"   # 用户明确选编辑器：无后缀/未知类型按内容探测放行
    if ext_path:
        p = _safe_ext_path(ext_path, force)
        if not p:
            return jsonify({"ok": False, "err": "不支持的文件类型或文件不存在"}), 400
        text, err, used, has_bom = _read_text(p, enc=enc)
        if err:
            return jsonify({"ok": False, "err": err}), 400
        return jsonify({"ok": True, "name": os.path.basename(p), "path": p,
                        "text": text, "used_enc": used, "has_bom": has_bom,
                        "mtime": os.path.getmtime(p), "size": os.path.getsize(p)})
    name = request.args.get("name", "")
    p = _safe_path(name)
    if not p or not os.path.isfile(p):
        return jsonify({"ok": False, "err": "文件不存在"}), 404
    text, err, used, has_bom = _read_text(p, enc=enc)
    if err:
        return jsonify({"ok": False, "err": err}), 400
    return jsonify({"ok": True, "name": name, "text": text, "used_enc": used,
                    "has_bom": has_bom,
                    "mtime": os.path.getmtime(p), "size": os.path.getsize(p)})


@edit_bp.route("/api/ed/stat")
def ed_stat():
    """轻量查文件状态（mtime+size）：前端编辑器 tab 检测后台进程改动磁盘用。
    name=files/ 内文件名；path=外部绝对路径。文件不存在 err（被外部删除的场景，
    前端也该知道）。"""
    ext_path = (request.args.get("path", "") or "").strip()
    if ext_path:
        try:
            st = os.stat(ext_path)
            return jsonify({"ok": True, "mtime": st.st_mtime, "size": st.st_size})
        except OSError as e:
            return jsonify({"ok": False, "err": "文件不存在或不可访问: %s" % e}), 404
    name = request.args.get("name", "")
    p = _safe_path(name)
    if not p or not os.path.isfile(p):
        return jsonify({"ok": False, "err": "文件不存在"}), 404
    st = os.stat(p)
    return jsonify({"ok": True, "mtime": st.st_mtime, "size": st.st_size})


def _is_remote_path(p):
    """网盘路径判定：先归一再判（混用分隔符的 UNC 到 normpath 后才变成 UNC）。
    \\\\?\\C: 是本地长路径；\\\\?\\UNC\\... 与普通 UNC / 映射盘（GetDriveTypeW == 4）才算网盘。"""
    try:
        s = os.path.normpath(os.path.abspath(str(p or "")))
        drive = os.path.splitdrive(s)[0]
        if drive.startswith("\\\\"):
            if drive.startswith("\\\\?\\"):
                return drive.lower().startswith("\\\\?\\unc\\")
            return True
        if drive and len(drive) == 2 and drive.endswith(":"):
            import ctypes
            return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4
        return False
    except Exception:
        return False


def _write_backup(bytes_):
    """写失败时给用户留的原文件备份（放数据目录下，与网盘同一次失败的写通道无关）。"""
    try:
        d = os.path.join(DATA_DIR, "save_backup")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "%d_%d.bak" % (os.getpid(), time.time_ns() % 10**9))
        with open(path, "wb") as f:
            f.write(bytes_)
        return path
    except OSError:
        return None


def _overwrite_in_place(p, data):
    """网盘换名被拒时的就地覆写：不截断打开（r+b），先记原字节并落本地备份，
    写失败用同一句柄把原字节写回；回滚也失败时备份文件留在数据目录、错误信息带上路径。
    返回备份文件路径（成功时为 None）。"""
    backup = None
    try:
        with open(p, "rb") as rf:
            backup = rf.read()
    except OSError:
        pass
    bak_path = _write_backup(backup) if backup is not None else None
    if backup is None:
        # 目标读不到（新文件/无读权限）：直接写
        with open(p, "wb") as f:
            f.write(data)
        return None
    with open(p, "r+b") as f:
        try:
            f.seek(0)
            f.write(data)
            f.truncate(len(data))
            f.flush()
        except Exception as e:
            try:
                f.seek(0)
                f.write(backup)
                f.truncate(len(backup))
                f.flush()
            except Exception as e2:
                raise OSError("写入失败（%s），且回滚失败（%s）；原文件备份：%s"
                              % (e, e2, bak_path or "无")) from e
            if bak_path:
                try:
                    os.remove(bak_path)
                except OSError:
                    pass
            raise
    if bak_path:
        try:
            os.remove(bak_path)
        except OSError:
            pass
    return None


def _write_text_atomic(p, text, enc=None, bom=False, expect_mtime=None):
    """原子写文本（tmp+os.replace）。编码管线：
    - enc 含 gb（gb2312/gbk/gb18030）→ 按 gb18030 回写——打开什么编码存什么
      编码（恒按 utf-8 回写，GBK 文件 Ctrl+S 即整文件静默转码）
    - bom=True → utf-8-sig 回补 BOM（utf-8-sig 读侧会读掉 BOM，保存须回补）
    - newline='' 原样写（EOL 由前端按打开时原样还原）
    - tmp 名带 pid/纳秒（同文件并发保存不交叉写同一 tmp）
    - enc 带 (replace) 后缀 = 原文件有无法无损解码的字节：拒绝保存，不把替换符固化进原文件
    - 网盘（SMB/UNC/映射盘）换名或建 tmp 被拒时改为就地覆写（不截断写、失败回滚、
      先留本地备份）；兜底前按 expect_mtime 复检，防覆盖其他程序刚写入的内容
    返回 (ok, err, conflict)；conflict=True 表示 expect_mtime 已不匹配（调用方回 409）。"""
    real = "utf-8"
    if enc:
        e = str(enc).lower()
        # "utf-8(replace)" 不是合法 codec 名，且意味着原文件无法无损解码：按它写
        # 会把 U+FFFD 固化进原文件（原字节不可逆丢失），拒收
        if e.endswith(")") and "(" in e:
            return False, f"原文件无法无损解码（{enc}），不能按文本保存", False
        real = "gb18030" if e in ("gb2312", "gbk", "gb18030") or e.startswith("gb") else e
    # utf-8-sig 编码器无条件写 BOM，bom=False 会被无视（无 BOM 的 utf-8-sig
    # 探测文件保存后被强加 BOM）。统一归一到 utf-8，由 bom 决定升 sig
    if real == "utf-8-sig":
        real = "utf-8"
    # codec 白名单——读侧拒 UTF-16/32（BOM+NUL 双拒），写侧也要同一政策。
    # 白名单=前端下拉全集（gb* 已归一），其余（utf-16/utf-32/任意串）一律拒
    if real not in ("utf-8", "gb18030", "big5", "latin-1"):
        return False, f"不支持的保存编码: {enc}", False
    out_enc = "utf-8-sig" if (bom and real == "utf-8") else real
    ok, err = _atomic_write_tmp(p, text, out_enc)
    if ok:
        return True, None, False
    # 网盘（SMB/UNC/映射盘）换名或建 tmp 被拒：改为就地覆写兜底；本地盘保持原样报错
    if _is_remote_path(p):
        if expect_mtime is not None:
            try:
                cur = os.path.getmtime(p)
            except OSError:
                return False, "文件已不存在", True
            if abs(float(expect_mtime) - cur) > 0.001:
                return False, "磁盘文件已被其他程序修改", True
        try:
            _overwrite_in_place(p, text.encode(out_enc))
            return True, None, False
        except Exception as e:
            return False, f"临时文件/换名失败（{err}）；网盘就地覆写也失败：{e}", False
    return False, err, False


def _atomic_write_tmp(p, text, out_enc):
    """写同目录 tmp 再换名；失败清掉 tmp，返回 (ok, err)。"""
    tmp = "%s.%d.%d.tmp" % (p, os.getpid(), time.time_ns() % 10**9)
    try:
        with open(tmp, "w", encoding=out_enc, newline="") as f:
            f.write(text)
        # 刚写完的 tmp 可能正被安全软件扫描：短预算等一下。不给长预算——目标文件
        # 被用户用别的程序开着时，等多久都存不上，应该尽快告诉他
        from src.app_state import replace_retry
        replace_retry(tmp, p, budget=_SAVE_WAIT)
        return True, None
    except Exception as e:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        return False, str(e)


@edit_bp.route("/api/ed/save", methods=["POST"])
def ed_save():
    """覆盖保存：{name, text}（files/ 内）或 {path, text}（外部绝对路径，拖入文件）。
    - enc/bom：按打开时的编码与 BOM 状态回写（GBK 文件不被静默转 UTF-8）
    - expect_mtime：打开时的磁盘 mtime（外部路径）——不一致返回 409 conflict，
      防外部程序改动被内存旧内容覆盖（lost-update）
    - 外部 path 必须绝对路径（相对路径落点是进程 CWD，onefile 打包=TEMP）
    前端在关闭前保证已确认脏状态。"""
    data = request.get_json(force=True, silent=True) or {}
    text = data.get("text", "")
    if not isinstance(text, str):
        return jsonify({"ok": False, "err": "text 必须是字符串"}), 400
    save_enc = str(data.get("enc") or "").strip() or None
    save_bom = bool(data.get("bom"))
    # 外部绝对路径分支：写回原文件（白名单后缀 + 原子替换）
    ext_path = (data.get("path") or "").strip()
    if ext_path:
        if not os.path.isabs(ext_path):   # 相对路径的落点是进程 CWD（打包态 TEMP，重启即焚）
            return jsonify({"ok": False, "err": "路径必须是绝对路径"}), 400
        from src.app_state import reject_win_devpath
        if reject_win_devpath(ext_path):   # CON/COM1 写入永久阻塞（黑盒实测 30 并发泄漏 30 线程）
            return jsonify({"ok": False, "err": "路径包含 Windows 保留设备名"}), 400
        # 保存的放行口径必须与打开一致——用户在弹窗里明确选了编辑器
        # （打开走 force=1），保存时再按「有没有 NUL」拒掉就是把人晾在半路：
        # 改了半天的内容存不回去。唯一仍拒的是 _EXT_BIN 结构文件（写入文本
        # 即毁文件），而那类文件在打开时就已经被挡住了。
        if _ext_of(ext_path) in _EXT_BIN:
            return jsonify({"ok": False, "err": "不支持的文件类型"}), 400
        p = os.path.abspath(ext_path)
        # mtime CAS——磁盘已被外部改动（mtime 与打开时不一致）则 409，
        # 前端弹「磁盘已变化」三选（重开/覆盖/另存），不静默覆盖
        expect_mtime = data.get("expect_mtime")
        if expect_mtime is not None:
            # 非数值（str/dict 等）不能进 float 比较，统一 400
            if not isinstance(expect_mtime, (int, float)) or isinstance(expect_mtime, bool):
                return jsonify({"ok": False, "err": "expect_mtime 必须是数值"}), 400
            try:
                cur_mtime = os.path.getmtime(p)
            except OSError:
                return jsonify({"ok": False, "err": "文件已不存在", "conflict": True}), 409
            if abs(float(expect_mtime) - cur_mtime) > 0.001:
                return jsonify({"ok": False, "err": "磁盘文件已被其他程序修改",
                                "conflict": True}), 409
        ok, err, conflict = _write_text_atomic(p, text, save_enc, save_bom, expect_mtime)
        if conflict:
            return jsonify({"ok": False, "err": err, "conflict": True}), 409
        if not ok:
            return jsonify({"ok": False, "err": err}), 500
        return jsonify({"ok": True, "path": p, "mtime": os.path.getmtime(p)})
    p = _safe_path(data.get("name", ""))
    if not p:
        return jsonify({"ok": False, "err": "非法文件名"}), 400
    # files/ 内文件同样走 mtime CAS（与外部路径同一口径）
    expect_name = data.get("expect_mtime")
    if expect_name is not None:
        if not isinstance(expect_name, (int, float)) or isinstance(expect_name, bool):
            return jsonify({"ok": False, "err": "expect_mtime 必须是数值"}), 400
        try:
            cur = os.path.getmtime(p)
        except OSError:
            return jsonify({"ok": False, "err": "文件已不存在", "conflict": True}), 409
        if abs(float(expect_name) - cur) > 0.001:
            return jsonify({"ok": False, "err": "磁盘文件已被其他程序修改", "conflict": True}), 409
    ok, err, conflict = _write_text_atomic(p, text, save_enc, save_bom, expect_name)
    if conflict:
        return jsonify({"ok": False, "err": err, "conflict": True}), 409
    if not ok:
        return jsonify({"ok": False, "err": err}), 500
    return jsonify({"ok": True, "name": data.get("name"), "mtime": os.path.getmtime(p)})


@edit_bp.route("/api/ed/save_as", methods=["POST"])
def ed_save_as():
    """另存为：{new_name, text}。new_name 冲突时返回 err（前端提示后可改用覆盖保存）。"""
    data = request.get_json(force=True, silent=True) or {}
    name = data.get("new_name", "").strip()
    p = _safe_path(name)
    if not p:
        return jsonify({"ok": False, "err": "非法文件名（不含 \\ / : * ? \" < > |）"}), 400
    if os.path.exists(p):
        return jsonify({"ok": False, "err": "同名文件已存在"}), 409
    text = data.get("text", "")
    ok, err, _ = _write_text_atomic(p, text)   # 统一原子写（tmp 名带 pid/ns）
    if not ok:
        return jsonify({"ok": False, "err": err}), 500
    return jsonify({"ok": True, "name": name})


@edit_bp.route("/api/ed/rename", methods=["POST"])
def ed_rename():
    """重命名：{old, new}。同 files/ 内改名，新名冲突返回 err。"""
    data = request.get_json(force=True, silent=True) or {}
    po = _safe_path(data.get("old", ""))
    pn = _safe_path(data.get("new", "").strip())
    if not po or not pn or not os.path.isfile(po):
        return jsonify({"ok": False, "err": "原文件不存在"}), 404
    if os.path.exists(pn):
        return jsonify({"ok": False, "err": "同名文件已存在"}), 409
    try:
        from src.app_state import replace_retry
        replace_retry(po, pn, budget=_SAVE_WAIT)       # 同 _write_text_atomic：只等短暂占用
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500
    return jsonify({"ok": True, "name": data.get("new").strip()})


@edit_bp.route("/api/ed/delete", methods=["POST"])
def ed_delete():
    """删除文件：{name}。前端已做确认。"""
    data = request.get_json(force=True, silent=True) or {}
    p = _safe_path(data.get("name", ""))
    if not p or not os.path.isfile(p):
        return jsonify({"ok": False, "err": "文件不存在"}), 404
    try:
        os.remove(p)
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500
    return jsonify({"ok": True})


@edit_bp.route("/api/ed/open_dir", methods=["POST"])
def ed_open_dir():
    """在资源管理器中打开 files/ 目录。"""
    _ensure_dir()
    try:
        if os.name == "nt":
            os.startfile(FILES_DIR)  # noqa: startfile 仅 Windows
        else:
            import subprocess
            subprocess.Popen(["xdg-open", FILES_DIR])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500


@edit_bp.route("/api/ed/upload_img", methods=["POST"])
def ed_upload_img():
    """上传图片（.note 编辑器粘贴/选图）：multipart 字段 file。
    落盘 files/images/img_<时间戳>_<随机>.<ext>，返回 files/ 内相对路径
    （如 images/img_...png），前端存进 .note 数据，渲染时走静态路由。"""
    import uuid
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"ok": False, "err": "未收到文件"}), 400
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in _IMG_EXT:
        return jsonify({"ok": False, "err": f"不支持的图片类型 {ext or '(无后缀)'}"}), 400
    os.makedirs(IMAGES_DIR, exist_ok=True)
    # 魔数校验：防伪装成图片的脚本文件（png/jpg/gif/bmp/webp 各取头部特征）
    head = f.stream.read(12)
    f.stream.seek(0)
    if not _is_image_head(head, ext):
        return jsonify({"ok": False, "err": "文件内容与图片后缀不符"}), 400
    # 大小上限 10MB（截图粘贴足够；超大图拖垮 WebView 渲染）
    f.stream.seek(0, 2)
    size = f.stream.tell()
    f.stream.seek(0)
    if size > 10 * 1024 * 1024:
        return jsonify({"ok": False, "err": "图片超过 10MB 上限"}), 400
    name = f"img_{int(time.time())}_{uuid.uuid4().hex[:8]}{ext}"
    path = os.path.join(IMAGES_DIR, name)
    f.save(path)
    return jsonify({"ok": True, "url": "images/" + name})


def _is_image_head(head, ext):
    """按扩展名校验文件头魔数（防上传伪装脚本）。"""
    try:
        if ext == ".png":
            return head[:8] == b"\x89PNG\r\n\x1a\n"
        if ext in (".jpg", ".jpeg"):
            return head[:2] == b"\xff\xd8"
        if ext == ".gif":
            return head[:6] in (b"GIF87a", b"GIF89a")
        if ext == ".bmp":
            return head[:2] == b"BM"
        if ext == ".webp":
            return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    except Exception:
        return False
    return False


@edit_bp.route("/api/ed/img/<path:fn>")
def ed_img(fn):
    """静态出图：files/images/<fn>。.note 渲染时 <img src> 指到这里。
    防穿越：规范化后必须在 images/ 内，且扩展名白名单。"""
    p = os.path.normpath(os.path.join(IMAGES_DIR, fn))
    if not os.path.realpath(p).startswith(os.path.realpath(IMAGES_DIR) + os.sep):
        return jsonify({"ok": False, "err": "非法路径"}), 400
    ext = os.path.splitext(fn)[1].lower()
    if ext not in _IMG_EXT:
        return jsonify({"ok": False, "err": "非法类型"}), 400
    if not os.path.isfile(p):
        return jsonify({"ok": False, "err": "图片不存在"}), 404
    from flask import send_file
    return send_file(p, mimetype=_IMG_EXT[ext])


@edit_bp.route("/api/ed/proxy_img", methods=["POST"])
def ed_proxy_img():
    """外部磁盘图片读取中转：{path: 绝对路径} → 复制进 files/images/，返回相对 url。
    .note 拖图插入用——WebView2 页面内 fetch('file:///…') 被安全策略拦截，
    直传 multipart 又拿不到原始 File 对象，只能由后端读文件代劳。
    校验复用 upload_img 同款：后缀白名单 + 魔数 + 10MB 上限。"""
    import uuid
    data = request.get_json(force=True, silent=True) or {}
    path = data.get("path") or ""
    ext = os.path.splitext(path)[1].lower()
    if ext not in _IMG_EXT:
        return jsonify({"ok": False, "err": f"不支持的图片类型 {ext or '(无后缀)'}"}), 400
    p = os.path.abspath(path)
    if not os.path.isfile(p):
        return jsonify({"ok": False, "err": "文件不存在"}), 404
    try:
        with open(p, "rb") as f:
            head = f.read(12)
            if not _is_image_head(head, ext):
                return jsonify({"ok": False, "err": "文件内容与图片后缀不符"}), 400
            f.seek(0, 2)
            if f.tell() > 10 * 1024 * 1024:
                return jsonify({"ok": False, "err": "图片超过 10MB 上限"}), 400
    except OSError as e:
        return jsonify({"ok": False, "err": f"读取失败: {e}"}), 400
    os.makedirs(IMAGES_DIR, exist_ok=True)
    name = f"img_{int(time.time())}_{uuid.uuid4().hex[:8]}{ext}"
    try:
        shutil.copyfile(p, os.path.join(IMAGES_DIR, name))
    except OSError as e:
        return jsonify({"ok": False, "err": f"复制失败: {e}"}), 400
    return jsonify({"ok": True, "url": "images/" + name})
