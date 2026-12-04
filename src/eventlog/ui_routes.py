# -*- coding: utf-8 -*-
"""日志查看 / 后端日志 / 回放搜索的路由组（积木 2.0 批 3 从组装根 server.py 下沉回本域）。

- /api/backend_log*         后端日志缓冲的查询 / 导出 / 保存 / 清空（实现在 core.backend_log）
- /api/frontend_log         前端 JS 异常上报（脱敏后记进同一缓冲）
- /api/log_dir*             日志库目录信息与打开
- /api/open_log_file        在前端打开日志文件 tab
- /api/log/<name>、replay/* 按行读 / 回放定位（索引实现在 core.log_index）
- /api/log_count|log_page|log_search|log_search_page   分页与全文搜索
- /api/log_open_external    用系统默认程序打开日志文件
- /api/file_info|read_text|new_log|hash_file|recent   文件信息 / 读文本 / 新日志 / 哈希 / 最近打开
- /api/ai/diff_logs         AI 的日志对比

串口日志的路径解析（_resolve_log_path）在 term 域（serial_*.log 的拥有者），
经能力表取用，term 域不在时按「文件不存在」降级。editor 的文件类型判断同理
走能力表。本模块只有路由与其私有辅助，原文逐字搬运。蓝图不设 url_prefix。
"""
import hashlib
import json
import os
import re
import sys
import time

from flask import Blueprint, Response, jsonify, request

from src import app_state as _st
from src.app_state import (
    DEFAULT_LOG_DIR, _get_log_index, _load_config, _log_index_cache,
    _log_index_lock, _ports, _ports_lock, _save_config,
)
from src.core import capability as _cap

log_bp = Blueprint("logs", __name__)


def _q_int(key, default=0, lo=None, hi=None):
    """query 整数安全转换（a238 P3：原裸 int() 对非数字参数抛 ValueError →
    Flask HTML 500）。非法值回落 default，再按 lo/hi 钳制。
    （与 term/routes.py 的同名函数同款——那边管连接族的 query，这边管日志族。）"""
    try:
        v = int(request.args.get(key, default))
    except (TypeError, ValueError):
        v = default
    if lo is not None: v = max(lo, v)
    if hi is not None: v = min(hi, v)
    return v


def _resolve_log_path(name_or_path):
    """term 域的串口日志路径解析，经能力表取用（积木 2.0 批 3）。
    term 域不在时无从解析，按「文件不存在」降级（调用方据此 404）。"""
    tr = _cap.lookup("term", "routes")
    if tr is None:
        return None
    return tr._resolve_log_path(name_or_path)


# ---- 升级功能（v2.1.0）：客户端检查/应用 + 发布端分发服务控制 ----
@log_bp.route("/api/backend_log")
def api_backend_log():
    """后端日志快照（2.4.4，用户需求）：点标题栏版本号查看。

    日志只驻内存（src/backend_log.py 环形缓冲），不写盘——所以这里每次
    读的都是本进程启动至今的输出。since/limit 支持前端增量拉取（轮询时
    只拿新行），首次打开传 since=0 即取最近的若干行。
    """
    from src.core import backend_log
    # a601 对抗审计 D3：since 与 limit **分开**解析。原来共用一个 try，
    # 传错 limit（如 `limit=abc`/`1.5`/`0x10`）会把合法的 since 也重置成 0，
    # 于是游标跳到最新、中间整段永久丢失（实测 6100→7100 丢 500 行，且
    # truncated=False 让调用方以为追平了）。任一参数非法只重置它自己。
    try:
        since = int(request.args.get("since") or 0)
    except (TypeError, ValueError):
        since = 0
    try:
        raw_limit = request.args.get("limit")
        limit = int(raw_limit) if raw_limit not in (None, "") else 500
    except (TypeError, ValueError):
        limit = 500
    # 2.4.4：上限从 2000 放宽到 50000——缓冲已是 10MB，面板首屏与导出都
    # 需要一次取全（2000 行对 10MB 缓冲是残缺的，用户明确说要「很多信息」）。
    # a600：limit<=0 表示「不限量」（前端首屏用），不能被钳成 1，否则首屏
    # 只能拿到 1 行、lastSeq 又跳到最新，中间日志永久丢失。
    # a601 对抗审计 D1：但「不限量」本身是个放大器——满缓冲单次响应可达
    # 117MB/1.4s，同源页面循环触发就能把进程拖死。这里把全量钳到 50000 条
    # （导出走 /api/backend_log/save 后端落盘，不受此限）。
    if limit > 0:
        limit = min(limit, 50000)
    else:
        limit = 50000
    return jsonify({"ok": True, **backend_log.snapshot(since=since, limit=limit)})


def _backend_log_export_text():
    """拼装导出正文（导出下载与「保存到文件」共用同一份内容）。"""
    import platform
    from src.core import backend_log
    from src.core.version import APP_VERSION
    # 导出必须取**全部**条目。原来写死 limit=50000，而 10MB 缓冲在短行场景
    # 下能装更多条，超出的部分会被静默截断——用户导出一份残缺日志却看不出
    # 少了什么。a601：改用流式迭代器（iter_entries），不再把全部条目转成
    # dict 列表——那样 10MB 短行缓冲光中间结构就要额外几十到几百 MB。
    st = backend_log.stats()
    lines = []
    lines.append("=" * 70)
    lines.append("前端控制台 v%s 后端日志导出" % APP_VERSION)
    lines.append("=" * 70)
    lines.append("导出时间 : %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    lines.append("程序版本 : v%s" % APP_VERSION)
    lines.append("Python   : %s" % sys.version.split()[0])
    lines.append("平台     : %s (%s)"
                 % (platform.platform(), platform.machine()))
    lines.append("打包形态 : %s" % ("frozen(exe)" if getattr(sys, "frozen", False)
                                    else "源码"))
    lines.append("缓冲统计 : %d 条 / %d 字符（上限 %d）· 已丢弃 %d 条"
                 % (st["entries"], st["used_chars"],
                    st["capacity_chars"], st["dropped"]))
    lines.append("=" * 70)
    lines.append("")
    lvmap = {"error": "[ERR]", "warn": "[WRN]"}
    for seq, ts, level, src, tag, text in backend_log.iter_entries(0):
        tag_s = ("[%s]" % tag) if tag else ""
        # src 只在不是 "log"（主动埋点）时显示——log 的 tag 已经说明了来源，
        # 再拼一个 "log" 会变成 "[main]log"，读着别扭
        src_s = "" if src in ("log", "") else src
        lv = lvmap.get(level, "[INF]")
        # a601 对抗审计 D10：日志内容可能夹带外部字符串（设备名、SSH banner、
        # 串口回显、URL 参数）。原样写出时 `\r` 会让前半行被视觉覆盖——
        # 任何被记录的内容都能伪造一条看起来合法的日志行；ESC 序列在终端
        # cat 时会执行清屏；NUL 会让编辑器把文件当二进制。日志是发给同事/
        # 贴进工单的证据，必须不可被污染。
        parts = (ts, lv, tag_s, src_s, _escape_ctrl(text))
        lines.append(" ".join(p for p in parts if p))
    return "\n".join(lines) + "\n"


_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _escape_ctrl(text):
    """把 C0 控制字符转义成可见形式（\\r → \\\\r 等），防伪造/终端控制。"""
    if not text:
        return text
    return _CTRL_RE.sub(lambda m: "\\x%02x" % ord(m.group(0)), text)


@log_bp.route("/api/backend_log/export")
def api_backend_log_export():
    """导出全部日志为纯文本（用户需求：增加导出功能）。

    头部带版本号 / 启动时间 / 平台 / 缓冲统计——用户明确要求「日志里要带上
    版本号，好追溯」。返回 text/plain。

    注意：壳内渲染层 `<a download>` 被 init.js 的全局链接拦截器
    preventDefault 掉（该拦截器为防就地导航而拦所有 a[href]），浏览器下载
    路径**走不通**。前端因此改走 /api/backend_log/save（壳的保存框 +
    后端写盘）。此接口保留给浏览器/自动化直连使用。
    """
    from src.core.version import APP_VERSION
    # a601 对抗审计 D9：文件名净化（版本号含中文/特殊字符时 CD 头会非法）
    fn = _safe_filename("backend-log-v%s-%s.txt" % (
        APP_VERSION, time.strftime("%Y%m%d-%H%M%S")))
    return Response(_backend_log_export_text(), mimetype="text/plain",
                    headers={"Content-Disposition":
                             'attachment; filename="%s"' % fn})


@log_bp.route("/api/backend_log/save", methods=["POST"])
def api_backend_log_save():
    """导出日志到文件。body 可带 {path}（用户在 Electron 壳保存框里选定的
    绝对路径）；不带则回落到桌面/用户目录直接写。

    2026-11-23 评审修正（此前注释与实现不符）：注释写「保存框由 Electron 壳
    弹出」，实现却仍去找 pywebview 时代的 main._save_file_dialog——那个函数
    已随 P4 删除，于是保存框永远弹不出来、每次导出都静默落桌面。现在保存框
    由前端经壳的 fc:save-as 弹出、把路径回传到这里；无壳（浏览器/自动化）
    调用不带 path，走原来的回落。
    path 经 export_target_err 校验：只拦「覆盖工具自身的 config/凭据/日志」。
    **真的落盘**了才返回 ok，前端据此提示。
    """
    import os
    from src.core.version import APP_VERSION
    body = _backend_log_export_text()
    picked = str((request.get_json(force=True, silent=True) or {}).get("path")
                 or "").strip()
    if picked:
        _perr = _st.export_target_err(picked)
        if _perr:
            return jsonify({"ok": False, "err": _perr}), 400
        path = picked
    else:
        fn = _safe_filename("backend-log-v%s-%s.txt" % (
            APP_VERSION, time.strftime("%Y%m%d-%H%M%S")))
        # 回落：桌面 → 用户目录（保证一定有落点）
        try:
            home = os.path.expanduser("~")
            desk = os.path.join(home, "Desktop")
            base = desk if os.path.isdir(desk) else home
        except Exception:
            base = os.getcwd()
        path = os.path.join(base, fn)
    try:
        if picked:
            # 用户已在保存框里确认过位置（含覆盖已有文件）：按选定路径原样写
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)
        else:
            # a601 对抗审计 D8：原来「os.path.exists 查重 + open 写入」是 TOCTOU，
            # 8 个并发导出实测只落 4 个不同文件（后写覆盖先写，返回的 path 指向
            # 被改写的文件）。用 "x" 模式（O_EXCL）原子抢名：抢占失败就递增序号。
            path = _write_unique(path, body)
    except Exception as e:
        return jsonify({"ok": False, "err": "写入失败：%s" % e}), 500
    return jsonify({"ok": True, "path": path,
                    "bytes": len(body.encode("utf-8"))})


def _safe_filename(name):
    """文件名白名单净化。

    a601 对抗审计 D9：原来直接拼 APP_VERSION。版本号改成含中文/`|`/`\\`
    时，save 会写盘 500 或尝试创建子目录；真实 HTTP 下 latin-1 编码失败
    还会直接断连。这里只保留安全字符，其余替换成下划线。
    """
    import re
    stem = str(name or "log")
    stem = re.sub(r'[^A-Za-z0-9._-]', '_', stem)
    return stem or "log.txt"


def _write_unique(path, body, tries=200):
    """以 O_EXCL 抢占文件名写入，冲突则加序号重试。返回实际写入路径。"""
    import os
    base, ext = os.path.splitext(path)
    cand = path
    for i in range(tries):
        if i:
            cand = "%s (%d)%s" % (base, i, ext or ".txt")
        try:
            with open(cand, "x", encoding="utf-8", newline="\n") as f:
                f.write(body)
            return cand
        except FileExistsError:
            continue
    # 极端情况：仍冲突就用时间戳兜底
    import time as _t
    cand = "%s-%d%s" % (base, int(_t.time() * 1000), ext or ".txt")
    with open(cand, "w", encoding="utf-8", newline="\n") as f:
        f.write(body)
    return cand


@log_bp.route("/api/backend_log/clear", methods=["POST"])
def api_backend_log_clear():
    """清空日志缓冲（只影响内存，不影响任何磁盘文件）。"""
    from src.core import backend_log
    backend_log.clear()
    return jsonify({"ok": True})


# ---- 前端 JS 异常上报（a624 日志审计盲区#3；a683 换壳时被连带删掉，
# 2026-11-30 工具内 AI 实测「POST /api/frontend_log -> 405」后恢复）----
# 前端两处在报：index.html 的 console 钩子（error / unhandledrejection，
# 1 秒最多 5 条）和 Monaco worker 的 onerror（5 秒节流）。原来这条路由写在
# main.py 的窗体路由堆里，换壳删窗体路由时一起没了，前端从此对着 405 上报——
# JS 崩溃在后端日志面板里零痕迹，正是 a624 要补的那个盲区。
# 现在放在日志路由这一族：脱敏、截断、不可抛出都由 backend_log 负责。
@log_bp.route("/api/frontend_log", methods=["POST"])
def api_frontend_log():
    from src.core import backend_log as _bl
    d = request.get_json(force=True, silent=True) or {}
    text = str(d.get("text") or "").strip()[:1200]
    if text:
        _bl.error("frontend", text)
    return jsonify({"ok": True})


@log_bp.route("/api/log_dir", methods=["GET", "POST"])
def api_log_dir():
    """GET 返回当前日志目录；POST 设置新目录（持久化，立即生效，日志库从此读新目录）。"""
    if request.method == "GET":
        return jsonify({"ok": True, "dir": _st.LOG_DIR, "default": DEFAULT_LOG_DIR})
    data = request.get_json(force=True) or {}
    new_dir = (data.get("dir") or "").strip()
    # 空字符串表示恢复默认目录
    if not new_dir:
        new_dir = DEFAULT_LOG_DIR
    new_dir = os.path.abspath(new_dir)
    try:
        os.makedirs(new_dir, exist_ok=True)
    except Exception as e:
        return jsonify({"ok": False, "err": f"无法创建目录: {e}"}), 400
    if not os.access(new_dir, os.W_OK):
        return jsonify({"ok": False, "err": "目录不可写"}), 400
    _st.LOG_DIR = new_dir  # 直接改 app_state 的运行时值：读端（term/routes、本模块）全部走 _st.LOG_DIR 属性访问，改目录立即生效
    _save_config({**_load_config(), "log_dir": new_dir})
    return jsonify({"ok": True, "dir": _st.LOG_DIR})


@log_bp.route("/api/log_dir/open", methods=["POST"])
def api_log_dir_open():
    """用系统资源管理器打开日志目录。壳内渲染层拦截 file:// 导航，必须后端调 explorer。"""
    try:
        data = request.get_json(force=True, silent=True) or {}
        d = data.get("dir")
        target = (str(d).strip() if isinstance(d, str) and d.strip() else _st.LOG_DIR)
        # a238 P2：去掉 makedirs——「打开目录」不该有创建目录的写副作用
        # （原实现可在任意路径凭空建目录树）；目录不存在就 404
        if not os.path.isdir(target):
            return jsonify({"ok": False, "err": "目录不存在"}), 404
        # os.startfile 偶发静默失败（无控制台形态错误不可见），explorer.exe 更可靠
        import subprocess
        subprocess.Popen(["explorer.exe", target], close_fds=True)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 400


# 迁移时「拷不动就中止」的根级文件后缀：关键配置（*.json——cmdlib/config/
# 凭据）+ 证书/私钥（web_h2_key.pem 等工具自签 HTTPS 证书）。这些丢了
# 不是「尽力而为」能接受的：私钥复制失败却照常 rmtree 旧目录 = 静默丢失。
#（对抗审计 P2-4；此前只按 .json 判，把私钥排除在了严格校验之外。）
# 子目录通道里的「丢了不可恢复」后缀：证书 / 私钥。子目录通道整体是尽力
# 复制（strict 只认 files/），此前子目录内的 .pem/.key 拷失败走 skipped、
# 随后删旧目录 = 私钥静默丢失（2026-11-23 总审计 F3：根级补了、子目录没补）。
# 刻意**不含 .json**：子目录里的 json 多是可重新下载的缓存或普通附件，一个
# 文件被杀软占用就中止整次迁移过于激进——中止面只给真正不可再生的东西。
@log_bp.route("/api/open_log_file", methods=["POST"])
def api_open_log_file():
    """在资源管理器中打开日志目录并选中指定日志文件（仅 Windows 支持 /select）。"""
    data = request.get_json(force=True, silent=True) or {}
    name = data.get("name")
    if not name or not isinstance(name, str):
        return jsonify({"ok": False, "err": "need name"}), 400
    # a238 P3（第5轮A1）：日志家族统一防线——此前裸 os.path.join(LOG_DIR, name)，
    # ../ 或绝对分量可对任意路径做存在性探测 + explorer /select 弹窗骚扰
    path = _resolve_log_path(name)
    if not path:
        return jsonify({"ok": False, "err": "not found"}), 404
    try:
        if not os.path.isfile(path):
            return jsonify({"ok": False, "err": "not found"}), 404
        import subprocess
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer.exe", "/select,", path])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", _st.LOG_DIR])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500

@log_bp.route("/api/log/<name>")
def api_log_read(name):
    # 与其他日志路由统一防线：Flask 默认转换器只挡 / 不挡 %5C（解码为 \），
    # Windows 上反斜杠是合法分隔符，join 后 ..\ 可逐级逃出 LOG_DIR
    path = _resolve_log_path(name)
    if not path:
        return jsonify({"ok": False, "err": "not found"}), 404
    # a238 P3-4：整读加 30MB 上限（原 G 级外部日志单请求内存爆点；/api/read_text
    # 有限额而此处漏）——超限只取前 30MB 并打截断标记
    _cap = 30 * 1024 * 1024
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read(_cap + 1)
    if len(text) > _cap:
        text = text[:_cap] + "\n\n……（超过 30MB 上限，已截断——请用日志查看器分页打开）"
    return Response(text, mimetype="text/plain")

@log_bp.route("/api/replay/<name>")
def api_replay(name):
    """回放元信息：总行数 + 首末有效时间戳 + 时长。
    不再把全量行 JSON 拉给前端（G 级日志会几百 MB 且拖拽全量重建 DOM 卡死）。
    行数据改由 /api/replay_page 按需分页拉取，按时间跳转走 /api/replay_seek。
    ts<=0 的行（脏数据如 '0\\tinfo\\t'、注释行）不参与首末时间计算——
    曾经因末尾脏行 ts=0 把时长算成负数（-29804419:-19）。"""
    path = _resolve_log_path(name)
    if not path:
        return jsonify({"ok": False, "err": "not found"}), 404
    idx = _get_log_index(path)
    total = idx.total
    if not total:
        return jsonify({"ok": True, "total": 0, "first_ts": 0, "last_ts": 0, "dur": 0})
    ts_arr = idx.ts_list()
    # ts_list 已把非法行用前值填充；首端无效行填充为 0，扫到第一个 >0 为止
    first_ts = 0
    for v in ts_arr:
        if v > 0:
            first_ts = v
            break
    last_ts = ts_arr[-1]
    dur = max(0, (last_ts - first_ts) / 1000) if first_ts > 0 and last_ts > 0 else 0
    return jsonify({"ok": True, "total": total, "first_ts": first_ts, "last_ts": last_ts, "dur": dur})

@log_bp.route("/api/replay_page")
def api_replay_page():
    """回放分页取行：name + offset(0-based) + limit。行数据按需拉取，
    前端永不持有全量行。limit 上限 5000（播放前进一屏足够）。"""
    name = request.args.get("name", "")
    offset = _q_int("offset", 0, lo=0)
    limit = _q_int("limit", 500, lo=1, hi=5000)
    path = _resolve_log_path(name)
    if not path:
        return jsonify({"ok": False, "err": "not found"}), 404
    idx = _get_log_index(path)
    lines = idx.get_page(offset, limit)
    # 回放按 ts 驱动，清掉 ts=0 的脏行（如 '0\\tinfo\\t'），避免播放循环错乱
    lines = [l for l in lines if l.get("ts", 0) > 0 or l["tag"] == "comment" or l["text"]]
    return jsonify({"ok": True, "lines": lines, "total": idx.total})

@log_bp.route("/api/replay_seek")
def api_replay_seek():
    """按时间戳定位回放起始行号：name + ts(毫秒)。
    二分 O(log n)，前端拖拽进度条时无需全量扫描。"""
    name = request.args.get("name", "")
    ts_ms = _q_int("ts", 0, lo=0)
    path = _resolve_log_path(name)
    if not path:
        return jsonify({"ok": False, "err": "not found"}), 404
    idx = _get_log_index(path)
    row = idx.seek_ts(ts_ms)
    return jsonify({"ok": True, "row": row, "total": idx.total})


@log_bp.route("/api/log_count")
def api_log_count():
    """返回日志总行数。name=日志名或绝对路径。"""
    name = request.args.get("name", "")
    path = _resolve_log_path(name)
    if not path:
        return jsonify({"ok": False, "err": "not found"}), 404
    idx = _get_log_index(path)
    if not idx._loaded:
        idx.build()
    return jsonify({"ok": True, "total": idx.total, "path": path})

@log_bp.route("/api/log_page")
def api_log_page():
    """按行号分页读取日志。name=日志名或绝对路径，offset=起始行(0-based)，limit=行数。"""
    name = request.args.get("name", "")
    offset = _q_int("offset", 0, lo=0)
    limit = _q_int("limit", 100, lo=1)
    limit = min(limit, 500)  # 单次上限防大请求
    path = _resolve_log_path(name)
    if not path:
        return jsonify({"ok": False, "err": "not found"}), 404
    idx = _get_log_index(path)
    lines = idx.get_page(offset, limit)
    return jsonify({"ok": True, "lines": lines, "offset": offset, "total": idx.total})

@log_bp.route("/api/log_search")
def api_log_search():
    """在日志文件搜索关键字。name=日志名或绝对路径，q=关键字，offset=起始行，limit=命中上限。
    count_total=0（续载）时跳过全量计数，只取下一批命中，速度大幅提升。
    exclude=排除模式，多个用 | 分隔，支持正则；命中任一段则该行剔除。"""
    name = request.args.get("name", "")
    q = request.args.get("q", "")
    exclude = request.args.get("exclude", "")
    offset = _q_int("offset", 0, lo=0)
    limit = _q_int("limit", 200, lo=1)
    count_total = request.args.get("count_total", "1") != "0"
    path = _resolve_log_path(name)
    if not path:
        return jsonify({"ok": False, "err": "not found"}), 404
    idx = _get_log_index(path)
    res = idx.search(q, limit=limit, start_offset=offset, count_total=count_total, exclude=exclude)
    return jsonify({"ok": True, **res})

@log_bp.route("/api/log_search_page")
def api_log_search_page():
    """按命中序号取页：第 [hit_start, hit_start+count) 条命中（依赖全量扫描建立的命中索引）。
    前端稀疏窗口缓存滚远回载时用，O(1) seek 毫秒级，不重扫不重计。"""
    name = request.args.get("name", "")
    q = request.args.get("q", "")
    exclude = request.args.get("exclude", "")
    hit_start = _q_int("hit_start", 0, lo=0)
    count = _q_int("count", 500, lo=1)
    path = _resolve_log_path(name)
    if not path:
        return jsonify({"ok": False, "err": "not found"}), 404
    idx = _get_log_index(path)
    lines = idx.search_page(q, hit_start, min(count, 500), exclude=exclude)
    total_hits = len(idx._hits_by_q.get((q, exclude or ""), ()))  # 复合键取命中索引长度
    return jsonify({"ok": True, "lines": lines, "hit_start": hit_start, "total_hits": total_hits})

@log_bp.route("/api/log_open_external", methods=["POST"])
def api_log_open_external():
    """打开外部日志文件（任意路径），返回可用的 name 标识供后续 log_count/page/search 用。
    body: {path: 绝对路径}。"""
    data = request.get_json(force=True, silent=True) or {}
    p = (data.get("path") or "").strip()
    if not p or not os.path.isfile(p):
        return jsonify({"ok": False, "err": "文件不存在"}), 400
    return jsonify({"ok": True, "name": p, "size": os.path.getsize(p)})


@log_bp.route("/api/file_info", methods=["POST"])
def api_file_info():
    """轻量文件信息：大小 + 是否文本后缀。前端打开文件前先探测，用于
    编辑器/阅读器分发决策（>20M 阅读器、20~30M 提示、其余可选）。
    body: {path: 绝对路径}。目录返回 {ok, is_dir: true}（拖文件夹进窗口
    → 设为文件树根，之前对目录返回 err 会误导前端弹"打开方式"窗）。"""
    data = request.get_json(force=True, silent=True) or {}
    from src.app_state import reject_win_devpath
    if reject_win_devpath(data.get("path")):   # a239：CON 等设备名 open/getsize 永久阻塞
        return jsonify({"ok": False, "err": "路径包含 Windows 保留设备名"}), 400
    p = (data.get("path") or "").strip()
    if not p:
        return jsonify({"ok": False, "err": "路径为空"}), 400
    # 2026-11-26 评审 B6 + 设计 6.3.4 补充：链接入口拒绝网络路径。
    # AI 输出的链接被点击时（聊天流 → file_info → DocView）若路径是
    # `\\服务器\共享\…`，os.path.isfile 会去建 SMB 连接（带凭据试探）。
    # 放在 isdir/isfile **之前**——这两个调用本身就会触发网络访问。
    if re.match(r"^[\\/]{2}", p) or p.lower().startswith("\\\\?\\unc\\"):
        return jsonify({"ok": False,
                        "err": "不支持网络路径（UNC）"}), 400
    if os.path.isdir(p):
        return jsonify({"ok": True, "is_dir": True})
    if not os.path.isfile(p):
        return jsonify({"ok": False, "err": "文件不存在"}), 400
    # 积木 2.0 批 3：editor_files 经能力表取（editor 域 provides 它）。原组装根
    # 里是函数内直接 import；改查表后 editor 域不在时 require 抛 CapabilityMissing
    # ——与原 ImportError 同为 500，行为等价。
    _ef = _cap.require("editor", "editor_files")
    _EXT_TEXT, _ext_of, _text_kind = _ef._EXT_TEXT, _ef._ext_of, _ef._text_kind
    # a357R：把内容分级透给前端——'text' 直接进编辑器；'mixed' 弹打开方式
    # 对话框让用户自己选（用户定调：至少能选，不能强制只给一种）；'binary'
    # 默认十六进制，但对话框仍给阅读器/编辑器选项（除 _EXT_BIN 结构文件）。
    _kind = _text_kind(p)
    _is_text = _kind == "text" or (_kind == "mixed" and _ext_of(p) in _EXT_TEXT)
    # 2026-11-26（Step 2）：补 mtime——文档面板的「文件已在磁盘上更改」横幅
    # 靠 `大小:修改时间毫秒` 判变化（docview/core.js 的 _revisionOf）。原来只
    # 返回 size，前端拿不到时间戳，revision 恒为 `size:0`，横幅要么永不出现
    # 要么因两次取到不同来源而误报。
    try:
        _st = os.stat(p)
        _size, _mt = _st.st_size, _st.st_mtime
    except OSError as e:
        return jsonify({"ok": False, "err": "读取失败: %s" % e}), 400
    return jsonify({"ok": True, "size": _size, "mtime": _mt,
                    "is_text": _is_text, "kind": _kind})


@log_bp.route("/api/ai/diff_logs", methods=["POST"])
def ai_diff_logs():
    """对比两份日志，返回差异。BSP 常用于对比"正常启动 vs 异常启动"日志。
    body: {a: 路径1, b: 路径2, mode: "line"|"summary", context: 上下文行数}
    - mode=line：行级 diff（基于 text 内容忽略时间戳），输出增/减/变化块
    - mode=summary：去重摘要，对比两份日志各自唯一行 + 出现次数，按频次差异排序
    context：line 模式下差异块上下文行数（默认 2）"""
    import difflib
    from collections import Counter
    data = request.get_json(force=True, silent=True) or {}
    pa = _resolve_log_path(data.get("a", ""))
    pb = _resolve_log_path(data.get("b", ""))
    if not pa or not pb:
        return jsonify({"ok": False, "err": f"日志路径解析失败: a={data.get('a')} b={data.get('b')}"}), 400
    mode = (data.get("mode") or "summary").strip()
    ctx = int(data.get("context", 2))
    ctx = max(0, min(ctx, 10))

    # 读两份日志的 text 行（忽略 ts，只取 tag+text 用于对比；纯外部日志 tag=text）
    def read_texts(path):
        idx = _get_log_index(path)
        if not idx._loaded:
            idx.build()
        out = []
        with open(path, "rb") as f:
            for i in range(idx.total):
                f.seek(idx.offsets[i])
                line = f.readline().decode("utf-8", errors="replace")
                p = idx._parse_line(line)
                # 对比键：tag+text（忽略 ts，因为两份日志时间戳必然不同）
                out.append((p.get("tag", "text"), p.get("text", "")))
        return out

    try:
        a_lines = read_texts(pa)
        b_lines = read_texts(pb)
    except Exception as e:
        return jsonify({"ok": False, "err": f"读取日志失败: {e}"}), 500

    a_name = os.path.basename(pa)
    b_name = os.path.basename(pb)

    if mode == "line":
        # 行级 diff：用 difflib 对 text 序列做差异比对
        a_texts = [t for _, t in a_lines]
        b_texts = [t for _, t in b_lines]
        sm = difflib.SequenceMatcher(a=a_texts, b=b_texts, autojunk=False)
        blocks = []
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                continue
            # 上下文
            cs = max(0, i1 - ctx)
            ce = min(len(a_texts), i2 + ctx)
            block = {
                "op": op,  # replace / delete / insert
                "a_range": [i1, i2], "b_range": [j1, j2],
                "a_ctx": [{"row": cs + k, "text": a_texts[cs + k]} for k in range(ce - cs) if cs + k < len(a_texts)],
                "b_ctx": [{"row": j1 + k, "text": b_texts[j1 + k]} for k in range(j2 - j1 + ctx) if j1 + k < len(b_texts)],
            }
            # 只保留差异行，上下文单独标
            block["a_lines"] = [{"row": i1 + k, "text": a_texts[i1 + k]} for k in range(i2 - i1)]
            block["b_lines"] = [{"row": j1 + k, "text": b_texts[j1 + k]} for k in range(j2 - j1)]
            blocks.append(block)
        return jsonify({"ok": True, "mode": "line", "a": a_name, "b": b_name,
                        "a_total": len(a_lines), "b_total": len(b_lines),
                        "diff_blocks": blocks, "diff_count": len(blocks)})

    # mode=summary：去重摘要，对比唯一行 + 出现次数
    def count_lines(lines):
        c = Counter()
        for tag, text in lines:
            # 去掉行内可变部分（时间戳已在 text 里就保留，对比时两份日志时间不同但内容同）
            key = text.strip()
            if not key:
                continue
            c[key] += 1
        return c
    a_cnt = count_lines(a_lines)
    b_cnt = count_lines(b_lines)
    all_keys = set(a_cnt) | set(b_cnt)
    only_a = []  # 只在 A 出现
    only_b = []  # 只在 B 出现
    diff_cnt = []  # 两边都有但次数差大
    for k in all_keys:
        ca = a_cnt.get(k, 0)
        cb = b_cnt.get(k, 0)
        if ca and not cb:
            only_a.append({"text": k, "a_count": ca})
        elif cb and not ca:
            only_b.append({"text": k, "b_count": cb})
        elif abs(ca - cb) > 0:
            diff_cnt.append({"text": k, "a_count": ca, "b_count": cb, "delta": cb - ca})
    # 按次数/差异排序
    only_a.sort(key=lambda x: -x["a_count"])
    only_b.sort(key=lambda x: -x["b_count"])
    diff_cnt.sort(key=lambda x: -abs(x["delta"]))
    return jsonify({"ok": True, "mode": "summary", "a": a_name, "b": b_name,
                    "a_total": len(a_lines), "b_total": len(b_lines),
                    "a_unique": len(a_cnt), "b_unique": len(b_cnt),
                    "only_a": only_a[:100], "only_b": only_b[:100],
                    "count_diffs": diff_cnt[:100],
                    "only_a_total": len(only_a), "only_b_total": len(only_b),
                    "count_diffs_total": len(diff_cnt)})


@log_bp.route("/api/read_text")
def api_read_text():
    """对比用读文本：q=文件名或绝对路径。
    日志库内文件名（log tab 的 meta.path 可能是裸名）走 _resolve_log_path 解析；
    其余绝对路径直接读（对比任意文本都有意义，只挡目录/不存在/超限）。
    a261（用户实锤 run.bat 被误判二进制）：中文 bat 常为 GBK——旧实现 utf-8
    replace 强解出 >5% 替换符→前端误判二进制。改为：NUL 字节判二进制
    （前 64KB），文本走 utf-8 严格→gb18030 严格→replace 三级探测，GBK
    文件正确还原中文；bin 标志显式回传，前端不再猜。"""
    q = request.args.get("q", "")
    from src.app_state import reject_win_devpath
    if reject_win_devpath(q):   # a239：设备名防线（黑盒 CON 实测挂死线程）
        return jsonify({"ok": False, "err": "路径包含 Windows 保留设备名"}), 400
    path = _resolve_log_path(q)
    if path is None:
        return jsonify({"ok": False, "err": "文件不存在或不可读"}), 400
    try:
        with open(path, "rb") as f:
            data = f.read(30 * 1024 * 1024 + 1)
        if len(data) > 30 * 1024 * 1024:
            return jsonify({"ok": False, "err": "文件过大（>30MB 上限）"}), 400
        if b"\x00" in data[:65536]:
            return jsonify({"ok": False, "err": "二进制文件", "bin": True}), 400
        enc_used = "utf-8"
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = data.decode("gb18030")
                enc_used = "gb18030"
            except UnicodeDecodeError:
                text = data.decode("utf-8", errors="replace")
        return jsonify({"ok": True, "name": os.path.basename(path),
                        "text": text, "enc": enc_used})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 400

@log_bp.route("/api/new_log", methods=["POST"])
def api_new_log():
    data = request.get_json(force=True)
    port_id = data.get("port_id")
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"ok": False, "err": "串口未连接"}), 500
    return jsonify({"log_path": p.new_log()})

@log_bp.route("/api/hash_file", methods=["POST"])
def api_hash_file():
    """文件哈希（程序员计算器的文件哈希面板）。
    body: {path} —— 一次流式读，同时算 MD5/SHA1/SHA256/SHA512/CRC32。
    大文件分块（8MB/块）不占内存。路径规则与 hex_files 同款：绝对路径 + 已存在。"""
    data = request.get_json(force=True, silent=True) or {}
    from src.app_state import reject_win_devpath
    if reject_win_devpath(data.get("path")):   # a239：CON 等设备名 open/getsize 永久阻塞
        return jsonify({"ok": False, "err": "路径包含 Windows 保留设备名"}), 400
    p = os.path.abspath((data.get("path") or "").strip().strip('"').strip("'"))
    if not os.path.isfile(p):
        return jsonify({"ok": False, "err": "文件不存在"}), 400
    import hashlib, zlib
    md5 = hashlib.md5(); sha1 = hashlib.sha1()
    sha256 = hashlib.sha256(); sha512 = hashlib.sha512()
    crc = 0
    size = 0
    try:
        with open(p, "rb") as f:
            while True:
                chunk = f.read(8 * 1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                md5.update(chunk); sha1.update(chunk)
                sha256.update(chunk); sha512.update(chunk)
                crc = zlib.crc32(chunk, crc)
    except Exception as e:
        return jsonify({"ok": False, "err": f"读取失败：{e}"}), 500
    return jsonify({"ok": True, "path": p, "size": size,
                    "md5": md5.hexdigest(),
                    "sha1": sha1.hexdigest(),
                    "sha256": sha256.hexdigest(),
                    "sha512": sha512.hexdigest(),
                    "crc32": format(crc & 0xFFFFFFFF, '08X').lower()})

@log_bp.route("/api/recent", methods=["GET", "POST", "DELETE"])
def api_recent():
    """GET 列表；POST 记录一条 {type,key,label,data}（或 {replace:[...]} 整表替换）；DELETE 清空。"""
    if request.method == "GET":
        return jsonify({"ok": True, "recent": _load_config().get("recent", [])})
    if request.method == "DELETE":
        _save_config({**_load_config(), "recent": []})
        return jsonify({"ok": True})
    data = request.get_json(force=True) or {}
    # a430：固定/取消固定（按 key 定位，翻转 pin 并即时落盘——无条件保存）
    if data.get("pin_toggle"):
        _key = str(data["pin_toggle"]).strip()
        cfg = _load_config()
        recent = cfg.get("recent", [])
        tgt = next((r for r in recent if r.get("key") == _key), None)
        if not tgt:
            return jsonify({"ok": False, "err": "条目不存在"}), 404
        if tgt.get("pin"):
            tgt.pop("pin", None)
        else:
            tgt["pin"] = True
            recent.remove(tgt)
            recent.insert(0, tgt)   # 新固定的排置顶区最前
        _save_config({**cfg, "recent": recent})
        return jsonify({"ok": True, "recent": recent})
    # 整表替换（前端单条删除后回写剩余列表）
    if isinstance(data.get("replace"), list):
        keep = []
        for it in data["replace"]:
            t = (it.get("type") or "").strip()
            if t not in ("ssh", "serial", "file", "telnet", "shell") or not (it.get("key") or "").strip():
                continue
            _e = {"type": t, "key": it["key"], "label": (it.get("label") or "").strip(),
                  "ts": it.get("ts") or 0, "data": it.get("data") or {}}
            if it.get("pin"):        # a430：回写保固定标记
                _e["pin"] = True
            keep.append(_e)
        keep.sort(key=lambda x: -x.get("ts", 0))  # 按 ts 新→旧
        # a430：固定项无条件保存——上限只裁未固定，固定项恒排置顶区
        #（原 [:_RECENT_MAX] 会把旧 ts 的固定项整条裁掉，实测 ⑥ 实锤）
        _pinned = [x for x in keep if x.get("pin")]
        _unpinned = [x for x in keep if not x.get("pin")][:_RECENT_MAX]
        keep = _pinned + _unpinned
        _save_config({**_load_config(), "recent": keep})
        return jsonify({"ok": True, "recent": keep})
    t = (data.get("type") or "").strip()
    # a581：补 shell（本地终端）与 telnet——设计核实实测两者原来都被 400 拒，
    # 即「最近打开」对它们从未生效（telnet 是既有缺陷，顺带修）。
    # claude 条目随 CLI 终端退役（2026-12-01）：不再接受，旧数据由前端过滤
    if t not in ("ssh", "serial", "file", "telnet", "shell"):
        return jsonify({"ok": False,
                        "err": "type 须为 ssh/serial/file/telnet/shell"}), 400
    item = {"type": t, "key": (data.get("key") or "").strip(),
            "label": (data.get("label") or "").strip(), "data": data.get("data") or {}}
    if not item["key"]:
        return jsonify({"ok": False, "err": "key 不能为空"}), 400
    return jsonify({"ok": True, "recent": _recent_add(item)})


# ============================================================
# 最近打开（SSH/串口/文件 快捷重开列表）
# ============================================================
# 存 config.json "recent" 键：[{type, key, label, ts, data{...}}...]，新→旧。
# key = 去重键（ssh:host:port:user / serial:COM3 / file:路径 / claude:session_id）；同 key 只留最新一条并置顶。
_RECENT_MAX = 20  # 列表上限，防无限膨胀
def _recent_add(item):
    """记录一条最近打开（去重置顶），返回更新后的列表。
    a430（用户令）：固定项（pin）无条件保存——重开同 key 保持固定；
    _RECENT_MAX 上限只裁未固定项，固定项永不淘汰。"""
    cfg = _load_config()
    recent = cfg.get("recent", [])
    key = item.get("key") or ""
    old = next((r for r in recent if r.get("key") == key), None)
    if old and old.get("pin"):
        item["pin"] = True          # 固定项重开：保持固定
    recent = [r for r in recent if r.get("key") != key]
    item["ts"] = int(time.time() * 1000)
    recent.insert(0, item)
    unpinned = [r for r in recent if not r.get("pin")]
    if len(unpinned) > _RECENT_MAX:
        _drop = {id(r) for r in unpinned[_RECENT_MAX:]}
        recent = [r for r in recent if id(r) not in _drop]
    cfg["recent"] = recent
    _save_config(cfg)
    return recent
