# -*- coding: utf-8 -*-
"""harness_uploads 附件目录自动清理 + 数据目录存储感知。

用户拍板的清理策略：
- 超期删除：附件保留半年（180 天，按 mtime）；
- 容量上限 1GB：超出删最古老的，删到剩余 ≤ 80%（819MB）为止；
- 触发时机：启动即清 + 每 24h 一次 + 上传成功后节流触发（10 分钟一次）。

存储感知（设置→数据目录展示）分两栏，按「随不随数据目录迁移走」分：
- 用户数据空间 = DATA_DIR 里随迁移走的部分（日志/笔记/附件/索引）。STATE_DIR
  就是 DATA_DIR（同一目录，一并随迁移改址）。
- 工具数据空间 = 固定在 工具目录\\data、不随迁的：ZCode 的家（会话库）、config
  与它的备份。不分的话，默认布局（DATA_DIR 就是工具目录\\data）下 ZCode 的家被算成
  「迁走就能腾出来」的，真迁走之后它又哪一栏都不算。
面板只显示数据目录这一个数（data_dir_total，与用户数据空间同一口径）。
"""
import os
import stat
import threading
import time
from src.core import capability as _cap

UPLOADS_MAX_AGE_S = 180 * 24 * 3600      # 半年
UPLOADS_MAX_BYTES = 1 << 30              # 1GB
UPLOADS_TARGET_PCT = 0.8                 # 超限删到剩余 80% 为止
# 用户令：串口日志后台永不删除，只允许用户在设置里手动删。
# 手动删除的「按天数」挡位（白名单：接口只认这几个值，不接受任意天数）
LOG_AGE_OPTIONS = (7, 30, 90)
# 用户令：AI 浏览器下载的删除入口统一放在 设置→数据目录→「可清理项」
# 里，且**只在那里**删——工具不自动删、AI 不删；想删别的只能用户自己去文件夹。
# 手动「按天数」挡位与串口日志同一组（同一个界面，体验统一）
DOWNLOAD_AGE_OPTIONS = LOG_AGE_OPTIONS
# 工具目录 data 顶层里**固定在这儿、不随数据目录迁移走**的目录：ZCode 的家。迁移时也不拷
# （data_routes._MIGRATE_STAY——两处必须是同一份名单，用例钉着）。config 与它的备份、
# data_backup 里的 config 镜像同理（迁移时根级文件排除它们），见 _is_stay_home_name。
_STAY_HOME_NAMES = ("zcode",)


def uploads_dir():
    # 复用 harness/consts._UPLOAD_DIR 单一源——两处独立拼路径的话，
    # 任一侧改址即清理与上传目标分家
    # 跨进程按需导入：consts 是 worker 侧模块，主进程这边直接 import（两张能力表
    # 按进程隔离，查不到）。harness 域不在时按它的现值拼同一个路径，清理照样能定位
    try:
        from src.harness.consts import _UPLOAD_DIR
    except ImportError:
        from src import app_state as st
        return os.path.join(st.STATE_DIR, "harness_uploads")
    return _UPLOAD_DIR


def _scan():
    items = []
    try:
        for fn in os.listdir(uploads_dir()):
            p = os.path.join(uploads_dir(), fn)
            try:
                if not os.path.isfile(p):
                    continue   # 只收文件：按 st_size 判在 POSIX 下会把目录计入
                st = os.stat(p)
                items.append((st.st_mtime, st.st_size, p))
            except OSError:
                pass
    except OSError:
        pass
    return items


def cleanup_uploads():
    """执行一轮清理。返回 (删除文件数, 释放字节)。"""
    items = _scan()
    now = time.time()
    removed = 0
    freed = 0
    keep = []
    for mt, sz, p in items:
        if now - mt > UPLOADS_MAX_AGE_S:
            try:
                os.remove(p)
                removed += 1
                freed += sz
            except OSError:
                keep.append((mt, sz, p))
        else:
            keep.append((mt, sz, p))
    total = sum(sz for _, sz, _ in keep)
    if total > UPLOADS_MAX_BYTES:
        keep.sort(key=lambda x: x[0])    # 最老在前
        target = int(UPLOADS_MAX_BYTES * UPLOADS_TARGET_PCT)
        for mt, sz, p in keep:
            if total <= target:
                break
            try:
                os.remove(p)
                removed += 1
                freed += sz
                total -= sz
            except OSError:
                pass
    return removed, freed


def _dir_size(root, skip=()):
    """目录总字节（深度遍历，坏项跳过；防呆：root 不存在返回 0）。
    skip：不数的条目的绝对路径——目录整棵不数、文件跳过（数据目录里固定在工具目录 data 的那几样，
    见 _stay_home）。"""
    skip_dirs = set()
    skip_files = {}
    for p in skip:
        if os.path.isdir(p):
            skip_dirs.add(os.path.normcase(os.path.realpath(p)))
        else:
            skip_files.setdefault(os.path.normcase(os.path.realpath(os.path.dirname(p))), set()).add(
                os.path.basename(p))
    total = 0
    real = os.path.realpath(root)
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
        # 不越界（junction/symlink 指回自身或祖先会造成死循环）
        kept = []
        for d in dirnames:
            rp = os.path.realpath(os.path.join(dirpath, d))
            if not rp.startswith(real + os.sep):
                continue
            if skip_dirs and os.path.normcase(rp) in skip_dirs:
                continue
            kept.append(d)
        dirnames[:] = kept
        drop = skip_files.get(os.path.normcase(os.path.realpath(dirpath)), ()) if skip_files else ()
        for fn in filenames:
            if fn in drop:
                continue
            try:
                total += os.stat(os.path.join(dirpath, fn)).st_size
            except OSError:
                pass
    return total


def _is_stay_home_name(name):
    """工具目录 data 顶层这个条目是不是「固定在这儿、不随数据目录迁移走」的：ZCode 的家，config
    与它的备份（.bak / .bad-*）。"""
    return name in _STAY_HOME_NAMES or name == "config.json" or name.startswith("config.json.")


def _entry_size(p):
    """一个条目占的字节：文件就是它的大小，目录整棵算；不在算 0。"""
    try:
        if os.path.isfile(p):
            return os.path.getsize(p)
    except OSError:
        return 0
    return _dir_size(p)


def _stay_home(data_dir):
    """data_dir 顶层里固定在工具目录 data、不随迁移走的条目 [(相对路径, 绝对路径)]。数据目录不是
    工具目录的 data 时为空——那时它们不在数据目录里。
    占用统计据此分栏：它们算「工具数据空间」，不算「用户数据空间」。"""
    from src import app_state as st
    tool = getattr(st, "TOOL_DATA_DIR", "") or ""
    if not (data_dir and tool) or not st.same_real_dir(data_dir, tool):
        return []
    try:
        names = sorted(os.listdir(tool))
    except OSError:
        return []
    out = [(n, os.path.join(tool, n)) for n in names if _is_stay_home_name(n)]
    mirror = os.path.join(tool, "data_backup", "config.json")
    if os.path.isfile(mirror):
        out.append((os.path.join("data_backup", "config.json"), mirror))
    return out


def _serial_log_files():
    """串口日志清单 [(mtime, size, path)]：只认工具自产的 serial_*.log。
    占用统计与手动清理共用这一份口径（统计多少 = 能删多少）。"""
    from src import app_state as st
    log_dir = getattr(st, "LOG_DIR", st.DEFAULT_LOG_DIR)
    return [(mt, sz, p) for mt, sz, p in _files_in(log_dir, suffix=".log")
            if os.path.basename(p).startswith("serial_")]


def _download_files():
    """AI 浏览器下载目录**第一层**的可清理文件 [(mtime, size, path)]。占用统计与
    手动清理共用这一份口径（统计多少 = 能删多少）。

    只看第一层：Chromium 下载的文件永远落在第一层（文件名已由壳清洗），用户自己
    在里面建的子文件夹不统计、不删除。跳过进行中的下载（*.crdownload）和
    reparse point（符号链接 / OneDrive 占位文件等——不跟随、不触发、不删）。"""
    from src import app_state as st
    root = st.download_dir()
    out = []
    try:
        names = os.listdir(root or "")
    except OSError:
        return out                       # 目录还没有（从没下载过）
    for fn in names:
        if fn.lower().endswith(".crdownload"):
            continue
        p = os.path.join(root, fn)
        try:
            s = os.stat(p, follow_symlinks=False)
        except OSError:
            continue
        if not stat.S_ISREG(s.st_mode) or (getattr(s, "st_file_attributes", 0) & 0x400):
            continue                     # 子文件夹 / 符号链接等：不碰
        out.append((s.st_mtime, s.st_size, p))
    return out


def _dlcache_files():
    """在线安装留下的安装包缓存 [(mtime, size, path)]：res_install 的两个候选
    目录各自**第一层**的普通文件（安装包、下载中的 .part、完成标记 .ok）。
    占用统计与手动清理共用这一份口径。子文件夹、reparse point 不统计、不删。
    （装完留下几百 MB 的安装包，是这里唯一有清理入口的地方。）"""
    from . import res_install as _ri
    out = []
    for root in _ri.download_cache_dirs():
        try:
            names = os.listdir(root)
        except OSError:
            continue                     # 目录还没有（从没在线装过）
        for fn in names:
            p = os.path.join(root, fn)
            try:
                s = os.stat(p, follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISREG(s.st_mode) or (getattr(s, "st_file_attributes", 0) & 0x400):
                continue
            out.append((s.st_mtime, s.st_size, p))
    return out


def _serial_log_bytes_older(files, days):
    """「删除超过 days 天」这个挡位能释放的字节数。"""
    cutoff = time.time() - int(days) * 86400
    return sum(sz for mt, sz, _p in files if mt < cutoff)


def _dl_recyclable(root):
    """删这里的文件能不能进系统回收站。只有本地固定硬盘才有回收站；网络位置、
    U 盘这类可移动盘上的删除是永久的（与文件树删除的限制相同）。判不出来按
    「不能」说——界面据此如实警告，不夸大成可恢复。"""
    root = root or ""
    try:
        # 先判空再取绝对路径：abspath("") 会变成当前工作目录，等于拿 cwd 所在的盘
        # 冒充答案（测试实锤：None / "" 曾被判成「能进回收站」）
        if not root or root.startswith("\\\\"):
            return False                     # 没有目录 / UNC 路径
        p = os.path.abspath(root)
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(p[:3]) == 3      # DRIVE_FIXED
    except Exception:
        return False


def _dl_recycle(p):
    """把一个下载文件移入系统回收站（可恢复）——沿用文件树删除的同一实现。
    回收站不可用或操作失败时**不删**：下载的是用户的文件，宁可这一项清不掉，
    也不退回永久删除。返回是否成功。"""
    try:
        _recycle_to_trash = _cap.lookup("editor", "file_tree")._recycle_to_trash
        ok, _err = _recycle_to_trash(p)
        return bool(ok)
    except Exception:
        return False


def _dl_bytes_older(files, days, now):
    """「删除超过 days 天」这个挡位对下载文件能释放的字节数。"""
    cutoff = now - int(days) * 86400
    return sum(sz for mt, sz, _p in files if mt < cutoff)


_usage_cache = {"ts": 0.0, "data": None}

_dir_total_cache = {"key": None, "ts": 0.0, "val": None}
_DIR_TOTAL_TTL = 60     # 秒，与 usage_stats 同节奏

_tool_space_cache = {"key": None, "ts": 0.0, "val": 0}
# 秒。工具数据空间里是 ZCode 的家（会话库，可达 GB 级），变得比用户数据空间慢得多；数据目录迁走
# 之后每算一次都要把整个工具目录的 data 深扫一遍，不该跟着用户数据空间每分钟来一次
_TOOL_SPACE_TTL = 600


def data_dir_total(force=False):
    """数据目录里随迁移走的那部分的大小——设置→数据目录面板显示的那一个数。固定在工具目录 data
    的 ZCode 的家、config 及备份不数（它们算工具数据空间，见 usage_stats），所以默认布局下这个数
    比目录在资源管理器里的属性小。

    60s TTL、按目录作键（数据目录迁移后自然失效）、manual_clean 后强制
    失效。不做缓存的话 /api/data_dir 每次 GET 都同步全量深扫，
    数万文件的目录会上到秒级，卡住打开面板。
    失败返回 **None 而不是 0**：0 是「空目录」，读不了是「统计不出来」，
    混在一起面板会把后者显示成「共 0 B」，用户误以为数据没了。
    """
    from src import app_state as st
    raw = getattr(st, "DATA_DIR", "") or ""
    key = os.path.normcase(os.path.abspath(raw)) if raw else ""
    now = time.time()
    c = _dir_total_cache
    if not force and key and c["key"] == key and c["ts"] \
            and now - c["ts"] < _DIR_TOTAL_TTL:
        return c["val"]
    val = None
    if key and os.path.isdir(key):
        try:
            val = _dir_size(key, [p for _rel, p in _stay_home(key)])
        except Exception:
            val = None
    c.update(key=key, ts=now, val=val)
    return val


def _tool_space(force=False):
    """工具数据空间 (目录, 字节)，单独缓存（按工具目录与「数据目录在不在它里面」作键）。
    两栏按「随不随迁移走」分，同一仓名单（_stay_home）：数据目录就是工具目录的 data 时，固定在
    这儿的只数进这一栏；数据目录在别处时整个工具目录的 data 都是固定的。"""
    from src import app_state as st
    tool_dir = getattr(st, "TOOL_DATA_DIR", "") or ""
    together = bool(tool_dir) and st.same_real_dir(st.DATA_DIR, tool_dir)
    # 值只依赖 tool_dir 与 together（两栏归属由「数据目录是否就在工具目录里」决定；具体在哪别的盘不进值）
    key = (os.path.normcase(os.path.abspath(tool_dir)) if tool_dir else "", together)
    now = time.time()
    c = _tool_space_cache
    if not force and c["key"] == key and c["ts"] and now - c["ts"] < _TOOL_SPACE_TTL:
        return tool_dir, c["val"]
    if together:
        val = sum(_entry_size(p) for _rel, p in _stay_home(st.DATA_DIR))
    else:
        val = _dir_size(tool_dir)
    c.update(key=key, ts=now, val=val)
    return tool_dir, val


def usage_stats(force=False):
    """两栏占用（用户数据空间 / 工具数据空间，见模块说明）+ 附件目录明细 + 可清理目标清单
    （设置页存储感知数据源）。
    60s TTL 缓存——DATA_DIR 含 G 级日志，反复进出设置页
    不该反复全量深扫；manual_clean 后 force 重扫。"""
    import time as _t
    now = _t.time()
    if not force and _usage_cache["data"] and now - _usage_cache["ts"] < 60:
        return _usage_cache["data"]
    from src import app_state as st
    up = uploads_dir()
    log_dir = getattr(st, "LOG_DIR", st.DEFAULT_LOG_DIR)
    idx_dirs = [os.path.join(st.DATA_DIR, "logs", "idx"),
                os.path.join(getattr(st, "BASE_DIR", st.DATA_DIR), "idx")]
    ask = os.path.join(st.STATE_DIR, "harness_ask")
    # 用户数据空间不数固定在工具目录 data 的那几样；它们在工具数据空间里（_tool_space，单独缓存）
    stay = [p for _rel, p in _stay_home(st.DATA_DIR)]
    tool_dir, tool_bytes = _tool_space(force)
    # 可清理目标不含任何「缓存窗口体」类目标：Electron 壳的缓存在它自己的
    # userData 里，工具不统计也不清。
    # 用户令「太长了，简化」：目标名只留短名，细节挪到各自的说明文字里
    _serial_logs = _serial_log_files()
    # 下载目录（用户令：默认 数据目录\download，可在设置里手动指定）。
    # 只有**默认目录**才算「工具自己的下载文件夹」，才进「可清理项」；用户手动指定
    # 的目录工具只往里存、不删——那里面可能有用户自己的文件。占用照常统计，
    # 设置页的「下载目录」一行据此显示
    dl_dir = st.download_dir()
    dl_default = st.download_dir_is_default()
    _dl_files = _download_files()
    dl_bytes = sum(sz for _mt, sz, _p in _dl_files)
    targets = {}
    if dl_default:
        # 口径与清理完全一致：第一层的普通文件，不含进行中的下载与子文件夹。
        # trash：删这里的文件能不能进回收站——界面据此如实警告
        targets["downloads"] = {
            "path": dl_dir, "bytes": dl_bytes, "name": "下载文件",
            "trash": _dl_recyclable(dl_dir),
            "age_options": list(DOWNLOAD_AGE_OPTIONS),
            "by_age": {str(d): _dl_bytes_older(_dl_files, d, now)
                       for d in DOWNLOAD_AGE_OPTIONS}}
    targets.update({
        "uploads": {"path": up, "bytes": _dir_size(up), "name": "会话附件"},
        # 占用只算**可被清理的那些**（serial_*.log）：此前数的是整个日志目录，
        # 而「全部清空」只删 serial 前缀——目录里有外来 .log 时清空后数字
        # 不归零。by_age = 各挡位「删除超过 N 天」能释放的字节数，供界面在
        # 用户点之前就说明会删多少。
        "logs": {"path": log_dir, "bytes": sum(sz for _mt, sz, _p in _serial_logs),
                 "name": "串口日志",
                 "age_options": list(LOG_AGE_OPTIONS),
                 "by_age": {str(d): _serial_log_bytes_older(_serial_logs, d)
                            for d in LOG_AGE_OPTIONS}},
        "idx": {"path": idx_dirs[0], "bytes": sum(_dir_size(d) for d in idx_dirs),
                "name": "日志索引"},
        "ask": {"path": ask, "bytes": _dir_size(ask), "name": "提问状态"},
        # 代码跳转索引（ctags tags + 白名单 + ELF 符号表——可重建的
        # 衍生数据，手动建/删走文件树右键，存储感知可见可清）
        "nav": {"path": os.path.join(st.DATA_DIR, "nav"),
                "bytes": _dir_size(os.path.join(st.DATA_DIR, "nav")),
                "name": "代码索引"},
    })
    # 在线安装留下的安装包缓存：目录里有东西才列出来。
    # trash：删这里的文件能不能进回收站——界面据此如实警告
    _dlc = _dlcache_files()
    if _dlc:
        # 两个候选目录（工具目录下、不可写时回退到 %TEMP%）可能都有文件：路径都给出来，
        # 「能不能进回收站」取两者的「与」——有一个不在本地硬盘上，就不能对用户说
        # 「能找回」（只按第一个目录算，提示的方向可能反）
        _dlc_roots = []
        for _mt, _sz, _p in _dlc:
            _r = os.path.dirname(_p)
            if _r not in _dlc_roots:
                _dlc_roots.append(_r)
        targets["dlcache"] = {
            "path": "\n".join(_dlc_roots), "bytes": sum(sz for _mt, sz, _p in _dlc),
            "name": "在线安装缓存",
            "trash": all(_dl_recyclable(_r) for _r in _dlc_roots)}
    data = {
        "user": {"path": st.DATA_DIR, "bytes": _dir_size(st.DATA_DIR, stay)},
        "tool": {"path": tool_dir, "bytes": tool_bytes},
        # 下载目录现状（给设置页）：custom=true 表示用户手动指定——不进可清理项
        "download_dir": {"path": dl_dir, "custom": not dl_default,
                         "default_dir": st.download_default_dir(), "bytes": dl_bytes},
        "uploads": {"path": up, "bytes": targets["uploads"]["bytes"],
                    "max_bytes": UPLOADS_MAX_BYTES,
                    "max_age_days": UPLOADS_MAX_AGE_S // (24 * 3600)},
        "targets": targets,
    }
    _usage_cache["ts"] = now
    _usage_cache["data"] = data
    return data


def invalidate_usage_cache(tool=False):
    """占用缓存失效（下次 usage / data_dir 强制重扫）。手动清理后、下载落盘后
    调用——否则设置页最长 60s 内还显示旧占用。
    tool=True 连工具数据空间那份一起失效：它单独缓存着（见 _tool_space），下载落盘、
    改下载目录动的只是用户数据空间，不许把那 10 分钟的缓存打穿；手动清理两栏都给新的。"""
    _usage_cache["ts"] = 0.0
    _dir_total_cache["ts"] = 0.0
    if tool:
        _tool_space_cache["ts"] = 0.0


# ---- 手动清理（用户拍板「手动清理+可选范围」）--------------------
# 目标只含**衍生数据**（附件/日志/索引/缓存/提问状态）——笔记、命令库、
# 配置等用户数据永远不出现在这里。
# 例外（用户令）：AI 浏览器下载（downloads）——它是用户令指定的
# **唯一**删除入口；工具不自动删、policy 不删，只认用户在这里的手动点击

_CLEANABLE = ("uploads", "logs", "idx", "ask", "nav", "downloads", "dlcache")


def _files_in(root, suffix=None):
    """root 下文件清单 [(mtime, size, path)]。与 _dir_size 同款 reparse point
    剪枝：Windows 下 os.walk 默认下钻 junction（mklink /J
    无需管理员），不剪枝则 manual_clean 会删到目标目录之外——uploads 里被
    塞一个 junction 即可波及任意目录。"""
    out = []
    real = os.path.realpath(root)
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
        dirnames[:] = [d for d in dirnames
                       if os.path.realpath(os.path.join(dirpath, d))
                       .startswith(real + os.sep)]
        for fn in filenames:
            if suffix and not fn.endswith(suffix):
                continue
            p = os.path.join(dirpath, fn)
            try:
                st = os.stat(p, follow_symlinks=False)
                out.append((st.st_mtime, st.st_size, p))
            except OSError:
                pass
    return out


def _try_rm(p):
    try:
        os.remove(p)
        return True
    except OSError:
        return False


def manual_clean(target, mode, days=None):
    """手动清理入口。target ∈ uploads|logs|idx|ask|nav|downloads|dlcache；
    mode ∈ policy|all|older。policy=按各自保留策略；all=清空该类；
    older=仅串口日志与 AI 浏览器下载（用户令新增的手动挡位）：删除修改时间
    早于 days 天前的。days 必须是对应的白名单
    LOG_AGE_OPTIONS / DOWNLOAD_AGE_OPTIONS 之一，否则抛 ValueError——不接受
    任意天数，也不「假成功 0 项」。dlcache（在线安装缓存）只认 all，
    且安装进行中抛 ValueError。
    没有「窗口体缓存」这类目标：Electron 壳的缓存在它自己的 userData 里，
    工具不统计也不清。"""
    from src import app_state as st
    if mode == "older":
        age_ok = {"logs": LOG_AGE_OPTIONS,
                  "downloads": DOWNLOAD_AGE_OPTIONS}.get(target)
        if age_ok is None:
            return 0, 0                # 按天数挡位只对串口日志 / AI 浏览器下载有意义
        if days not in age_ok:
            raise ValueError("days 必须是 %s 之一" % (age_ok,))
    elif target not in _CLEANABLE or mode not in ("policy", "all"):
        return 0, 0
    removed = 0
    freed = 0
    invalidate_usage_cache(tool=True)   # 清理后占用缓存失效（下次 usage 强制重扫，两栏都是）

    if target == "uploads":
        if mode == "policy":
            removed, freed = cleanup_uploads()
        else:
            for _mt, sz, p in _files_in(uploads_dir()):
                if _try_rm(p):
                    removed += 1
                    freed += sz

    elif target == "logs":
        # 用户令：串口日志**后台永不删除**——只有用户在这里手动点击才删：
        #   · older：删除超过 N 天（N ∈ LOG_AGE_OPTIONS）的旧日志
        #   · all  ：全部清空
        #   · policy：不删任何东西（工具不替用户判断）
        # 三种都只碰工具自产的 serial_*.log，日志目录里别的文件不动。
        if mode == "policy":
            pass                        # 按策略：对串口日志不删任何东西
        elif mode == "older":
            cutoff = time.time() - int(days) * 86400
            for mt, sz, p in _serial_log_files():
                if mt < cutoff and _try_rm(p):
                    removed += 1
                    freed += sz
        else:
            for _mt, sz, p in _serial_log_files():
                if _try_rm(p):
                    removed += 1
                    freed += sz

    elif target == "idx":
        # 自实现按 atime/mtime 双目录清理（口径与前端声明一致）：
        # cleanup_stale_idx 只清 legacy BASE_DIR/idx，LogIndex 实际写
        # DATA_DIR/logs/idx——复用它的话 policy 对现行目录空转
        dirs = [os.path.join(st.DATA_DIR, "logs", "idx"),
                os.path.join(getattr(st, "BASE_DIR", st.DATA_DIR), "idx")]
        cutoff = time.time() - 3 * 86400
        for d in dirs:
            for _mt, sz, p in _files_in(d, suffix=".idx"):
                if mode == "policy":
                    try:
                        s2 = os.stat(p)
                        if max(s2.st_atime, s2.st_mtime) >= cutoff:
                            continue   # policy：3 天内用过的保留
                    except OSError:
                        continue
                if _try_rm(p):
                    removed += 1
                    freed += sz

    elif target == "ask":
        ask = os.path.join(st.STATE_DIR, "harness_ask")
        items = _files_in(ask)
        if mode == "policy":
            items.sort(key=lambda x: x[0], reverse=True)   # 新在前
            items = items[500:]                            # 保留最近 500 个
        for _mt, sz, p in items:
            if _try_rm(p):
                removed += 1
                freed += sz

    elif target == "downloads":
        # 用户令：这是 AI 浏览器下载**唯一**的删除入口，且与串口日志
        # 同款——工具不自动删、AI 不删：
        #   · older：删除修改时间超过 N 天的下载文件
        #   · all  ：清空
        #   · policy：不删任何东西（工具不替用户判断）
        # 只碰下载目录第一层的普通文件（_download_files）：进行中的下载
        # （*.crdownload）、子文件夹、符号链接都不动。
        # 删法是**移入系统回收站**（_dl_recycle，与文件树删除同一实现）——下载的是
        # 用户的文件，删错能找回；所以这里不用 _try_rm，回收站失败就不删
        if not st.download_dir_is_default():
            return 0, 0                # 用户手动指定的目录：工具只往里存，不删
        if mode == "policy":
            pass
        else:
            cutoff = time.time() - int(days) * 86400 if mode == "older" else None
            for mt, sz, p in _download_files():
                if cutoff is not None and mt >= cutoff:
                    continue
                if _dl_recycle(p):
                    removed += 1
                    freed += sz

    elif target == "dlcache":
        # 在线安装留下的安装包缓存（装完留下几百 MB，是唯一有清理入口的地方）。
        # 工具不自动删**装好的包**——重装、强制重装时免下载；下载失败、
        # 校验不符的坏包由安装器当场清掉再重下（_online_doc_tool），不算在内。只认
        # 用户在这里的「全部清空」，按策略、按天数都不删。安装正在进行时不删：换源
        # 重试、下一项可能正要用它。删法同下载文件：移入回收站，回收站不可用就不删
        if mode == "all":
            try:
                from . import res_api as _ra
            except ImportError:
                _ra = None          # 服务进程启动时就会导入它，正常到不了这里；真到了也不拦
            if _ra is not None and _ra._state.get("running"):
                # 只把 ImportError 留给导入：raise 与 import 写在同一个 try 里，
                # 读起来像是 ImportError 会把「正在安装」也吞掉
                raise ValueError("正在安装：安装包缓存要等安装结束再清")
            for _mt, sz, p in _dlcache_files():
                if _dl_recycle(p):
                    removed += 1
                    freed += sz

    elif target == "nav":
        # 代码跳转索引——全部可重建（重跑右键建索引即恢复）。
        # policy 与 all 等价（整库删除，没有"部分保留"语义）；清后让查询
        # 缓存失效，跳转自动回到 no-index 态
        import shutil as _sh2
        _ni = _cap.lookup("editor", "nav_index")
        root = os.path.join(st.DATA_DIR, "nav")
        if os.path.isdir(root):
            before = _dir_size(root)
            for name in os.listdir(root):
                _sh2.rmtree(os.path.join(root, name), ignore_errors=True)
            freed += max(0, before - (_dir_size(root) if os.path.exists(root) else 0))
            removed += 1
        try:
            _ni._invalidate_cache()
        except Exception:
            pass

    return removed, freed


_last_ts = [0.0]


def cleanup_throttled():
    """上传路由成功后调（10 分钟节流，异步不阻塞响应）。"""
    now = time.time()
    if now - _last_ts[0] < 600:
        return
    _last_ts[0] = now

    def _run():
        try:
            cleanup_uploads()
        except Exception:
            pass
    threading.Thread(target=_run, daemon=True).start()


def start():
    """启动即清一轮，此后每 24h 一轮（守护线程，不挡启动）。"""

    def _loop():
        while True:
            try:
                cleanup_uploads()
            except Exception:
                pass
            time.sleep(24 * 3600)
    threading.Thread(target=_loop, daemon=True).start()
