# -*- coding: utf-8 -*-
"""客户端升级器（安装包形态）：检查 → 下载 → 校验 → 交给壳去装。

发布与在线升级全部走 electron-builder 的安装包（2026-12-01 用户令：升级 zip 这个
不要，需要完全被安装包替换掉）。zip 形态的那套「下载 zip、写 update.bat 整目录
替换」已删除——它在安装包形态下本来也跑不对：主程序是 Electron 壳，后端只是
resources\\backend\\ 里的 sidecar，它会把后端目录当成整个应用去替换，壳不换、
后端自杀还让壳弹「后端已退出」，结果是「换了半截、起不来」。

流程参照 ZCode 的做法（两段式，用户选时机）：
  1. 检查：GET manifest.json → 比版本。只进入「有新版本」，不自动下载
  2. 下载：用户点了才下，记进度、可取消。下到安装目录**同级**的
     <安装目录名>.update\\（安装器删不到的地方），sha256 校验，写 update-info.json
  3. 安装：用户点「重启以更新」。这里做最终校验，然后起壳的第二实例并带上
     --fc-install-update <安装包>；单实例锁把它转给正在运行的那一个，由它
     「先优雅收尾（后端关串口、停 worker，Job Object 收割全部子进程），再拉起
     安装器，然后退出」。安装器（--updated /S --force-run）沿用注册表里的原目录、
     静默跑旧卸载器（保留 resources\\backend\\data）、解包、自动启动新版。
     顺序是关键：安装器等约 1.3 秒就会结束还在跑的实例，先拉起会截断清理链。

- 只有正式安装包形态可用（install_mode）。调试版与正式版安装身份相同，升级会被
  正式版原地覆盖——调试版禁用，请用 打包.bat 选 2 重打包；源码形态无意义
- 暂存包与清单一致（文件名 + update-info.json 里的 sha256）就算「已下载」，重启后
  仍可「重启以更新」；与清单不一致的旧包在检查时清掉
- 完整性只有 sha256（没有代码签名证书）：清单与安装包出自同一台发布机，防损坏够用
- 现网的老客户端（zip 升级器）读到新清单会报错（它只认 zip）——那些机器需要从
  发布门户手动下载安装一次，之后就是这条链
- dev 模式（python 源码跑，非 PyInstaller frozen）不可用
"""
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

from src.core.version import APP_VERSION

_DL_SUFFIX = ".update"             # 暂存目录 = 安装目录同级的 <安装目录名>.update
_INFO = "update-info.json"         # 下载完成后的记录：重启后据此认「已下载」
_INSTALL_FLAG = "--fc-install-update"   # 起壳的第二实例时带的开关（见 electron/main.js）
_DL_REPLACE_WAIT = 90.0             # 下载好的包就位：安全软件扫一个大 exe 可能要几十秒

_LOCK = threading.Lock()
# 状态机：idle → update-available → download-progress → update-downloaded
_STATE = {"kind": "idle", "version": "", "sha256": "", "file": "", "size": 0,
          "got": 0, "total": 0, "err": "", "edition": ""}   # edition：待装包属于哪个发行版
_CANCEL = threading.Event()


def _cfg_url(new_url=None):
    """读写升级服务器地址（config.update_url，形如 http://192.0.2.10:8765/）。"""
    from src.app_state import _load_config, _save_config
    cfg = _load_config()
    if new_url is not None:
        u = (new_url or "").strip()
        if u and not u.endswith("/"):
            u += "/"
        cfg["update_url"] = u
        _save_config(cfg)
        return u
    u = (cfg.get("update_url") or "").strip()
    return u if not u or u.endswith("/") else u + "/"


def _ver_tuple(v):
    """'2.1.0' → (2,1,0)。非法段按 0 处理，永不抛——比较用途足够。"""
    out = []
    for seg in str(v or "").split("."):
        digits = "".join(ch for ch in seg if ch.isdigit())
        out.append(int(digits) if digits else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out[:3])


def install_mode():
    """当前是哪种形态："setup"（正式安装包）/ "debug"（调试版安装包，_internal\\src\\
    是明文源码）/ "dev"（源码运行）。在线升级只对 "setup" 开放。"""
    if not getattr(sys, "frozen", False):
        return "dev"
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if os.path.isfile(os.path.join(exe_dir, "_internal", "src", "main.py")):
        return "debug"
    return "setup"


def _install_dir():
    """安装根目录（壳 exe 所在目录）；不是正式安装包形态返回 None。"""
    if install_mode() != "setup":
        return None
    shell = os.environ.get("FC_SHELL_EXE", "")     # 壳拉起后端时注入
    if shell:
        return os.path.dirname(os.path.abspath(shell))
    # 兜底（环境变量缺失）：后端 exe 在 <安装目录>\\resources\\backend\\ 下，上三级
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(sys.executable))))


def _staging_dir():
    d = _install_dir()
    if not d:
        return None
    return os.path.join(os.path.dirname(d), os.path.basename(d) + _DL_SUFFIX)


def _fetch_manifest(base, timeout=5):
    """拉清单并校验：安装包形态、file 是纯文件名且以 .exe 结尾、带 sha256。

    对抗审计 P2（2026-12-01）：响应体限长；size/notes/version 统一强制类型——
    畸形清单（size="abc"、notes 是对象）不再让 check_update / run_update 抛
    500 HTML，前端只看到「JSON 解析失败」。"""
    url = base + "manifest.json"
    req = urllib.request.Request(url, headers={"User-Agent": "frontend-console-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(1 << 20)          # 清单不可能超过 1MB
    m = json.loads(data.decode("utf-8"))
    if not isinstance(m, dict):
        raise ValueError("manifest 不是对象")
    try:
        m["size"] = max(0, int(m.get("size") or 0))
    except (TypeError, ValueError):
        m["size"] = 0
    if not isinstance(m.get("notes"), str):
        m["notes"] = ""
    m["version"] = str(m.get("version") or "")
    for k in ("version", "file", "sha256"):
        if not m.get(k):
            raise ValueError("manifest 缺字段 %s" % k)
    if str(m.get("format") or "") != "setup":
        # 旧发布端还在发 zip 清单（或更老的格式）
        raise ValueError("发布端的清单不是安装包形态（format=%r）——发布者需要用新版"
                         "打包脚本重新发布" % m.get("format"))
    fn = str(m.get("file", ""))
    if not fn.lower().endswith(".exe"):
        raise ValueError("manifest 的 file 不是安装包（.exe）")
    # a238 P0-2：file 字段白名单——仅允许纯文件名。含 ../ 或绝对分量时，拼出来的暂存
    # 路径会把任意字节写到暂存目录之外（含开机启动目录），而且这里是可执行文件
    if (os.path.basename(fn) != fn or "/" in fn or "\\" in fn
            or ":" in fn or fn in (".", "..") or fn.startswith(".")):
        raise ValueError("manifest 的 file 字段非法（仅允许纯文件名）")
    return m


# ---- 发行版闸 ----
# 内部版与对外发布版本安装身份相同（同机互斥、会原地互相覆盖）。对外版的机器要是把升级
# 地址指到了内部版的发布端，一路点下去内网功能就被装回来；反过来内部版也会被换成对外版。
# 所以清单记着自己是哪个发行版（打包脚本发布时写），客户端检查 / 下载 / 安装三步都比对。

_EDITION_NAMES = {"internal": "内部版", "public": "对外发布版本"}


def _self_edition():
    """本安装是哪个发行版（与 tools/editions.py 的键同名）：包里还带着可裁剪的域 =
    "internal"，一个都不在 = "public"。运行时不读 FC_EDITION——那是打包时的事。"""
    from src.core import registry
    return "internal" if registry.any_trimmable_present() else "public"


def _manifest_edition(m):
    """清单属于哪个发行版。老清单没有 edition 字段：此前只有内部版走过发布流，当内部版。"""
    return str((m or {}).get("edition") or "internal")


def _edition_mismatch(m):
    """清单与本安装不是同一个发行版时，返回给用户看的说明；一致返回空串。"""
    me, it = _self_edition(), _manifest_edition(m)
    if me == it:
        return ""
    return ("发布端提供的是%s的安装包，本安装是%s——两个发行版本不能互相覆盖安装，"
            "请把升级服务器地址改成本发行版的发布端"
            % (_EDITION_NAMES.get(it, it), _EDITION_NAMES.get(me, me)))


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _info_path(staging):
    return os.path.join(staging, _INFO)


def _read_info(staging):
    try:
        with open(_info_path(staging), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def _write_info(staging, m):
    with open(_info_path(staging), "w", encoding="utf-8") as f:
        json.dump({"fileName": m["file"], "sha256": str(m["sha256"]).lower(),
                   "version": str(m.get("version") or ""),
                   "edition": _manifest_edition(m)}, f)     # 发布端不可达时安装前还要比发行版


def _staged_ok(m, staging):
    """暂存包与清单一致（文件在、大小对得上、update-info.json 记的 sha256 相同）。
    不在这里算哈希：几百 MB 的包每次检查都算一遍太慢——安装前再算（run_update）。"""
    p = os.path.join(staging, m["file"])
    if not os.path.isfile(p):
        return False
    size = m.get("size")
    if size and os.path.getsize(p) != int(size):
        return False
    info = _read_info(staging)
    return bool(info and info.get("fileName") == m["file"]
                and str(info.get("sha256") or "").lower() == str(m["sha256"]).lower())


def _cleanup_staging(staging, keep=None):
    """清掉暂存目录里与当前待装包无关的东西：别的安装包、下了一半的 .part、过时的
    记录文件。keep 是文件名；None 表示全清。只碰暂存目录第一层的 .exe / .part 和
    记录文件。保留了待装包时，它自己的记录文件也留着——重启后靠它认「已下载」。"""
    if not staging or not os.path.isdir(staging):
        return
    info_keep = bool(keep) and \
        str((_read_info(staging) or {}).get("fileName") or "") == str(keep)
    for n in os.listdir(staging):
        p = os.path.join(staging, n)
        if not os.path.isfile(p) or os.path.islink(p):
            continue
        if n == keep or (n == _INFO and info_keep):
            continue
        if n.endswith((".exe", ".part")) or n == _INFO:
            try:
                os.remove(p)
            except OSError:
                pass


def _set(**kw):
    with _LOCK:
        _STATE.update(kw)


def download_state():
    """给前端的状态快照（永不抛）。"""
    with _LOCK:
        return dict(_STATE)


def check_update():
    """拉清单并比对。返回前端直接可用的 dict（永不抛）。只有正式安装包形态才检查。"""
    cur = APP_VERSION
    mode = install_mode()
    base = _cfg_url()
    if mode != "setup":
        return {"ok": True, "current": cur, "configured": bool(base), "mode": mode}
    if not base:
        return {"ok": True, "current": cur, "configured": False, "mode": mode}
    staging = _staging_dir()
    try:
        m = _fetch_manifest(base)
    except Exception as e:
        # 连不上发布机是常态（发布机关机/换网）——ok=True + unreachable 标记，
        # 前端区分「服务器不在」和「接口炸了」
        return {"ok": True, "current": cur, "configured": True, "mode": mode,
                "unreachable": True, "err": str(e)[:200]}
    wrong = _edition_mismatch(m)
    if wrong:
        # 状态与暂存一并收回：留着「有新版本」的话，下载 / 安装两步会拿旧状态去打
        # 另一个发行版的发布端
        with _LOCK:
            _cleanup_staging(staging, keep=None)
            _STATE.update(kind="idle", version="", sha256="", file="", size=0,
                          got=0, total=0, err="", edition="")
        return {"ok": True, "current": cur, "configured": True, "mode": mode,
                "edition_mismatch": True, "err": wrong}
    latest = str(m.get("version") or "")
    has = _ver_tuple(latest) > _ver_tuple(cur)
    downloaded = False
    with _LOCK:
        busy = _STATE["kind"] == "download-progress"
        if not busy:
            try:
                # **判定 + 清理 + 落状态必须在同一临界区**（对抗审计 P2）：
                # 原来出锁后才清理/写状态，并发的 start_download 可在这两步之间
                # 把状态置 download-progress 并开线程写 .part，随后被这里删掉
                # 并覆盖状态（两个线程写同一个 .part）。
                if has:
                    _cleanup_staging(staging, keep=m["file"])
                    downloaded = _staged_ok(m, staging)
                    _STATE.update(kind="update-downloaded" if downloaded else "update-available",
                                  version=latest, sha256=str(m.get("sha256") or ""),
                                  file=m["file"], size=int(m.get("size") or 0),
                                  got=0, total=0, err="", edition=_manifest_edition(m))
                else:
                    _cleanup_staging(staging, keep=None)
                    _STATE.update(kind="idle", version="", sha256="", file="",
                                  size=0, got=0, total=0, err="", edition="")
            except OSError as e:
                # 暂存目录被占用/权限问题时不再 500：如实报告，状态保持原样
                return {"ok": True, "current": cur, "configured": True, "mode": mode,
                        "latest": latest, "has_update": has, "downloading": False,
                        "err": "暂存目录不可用：%s" % str(e)[:150]}
    return {"ok": True, "current": cur, "configured": True, "mode": mode,
            "latest": latest, "has_update": has, "downloading": busy,
            "notes": (m.get("notes") or "")[:4000],
            "size": m.get("size") or 0, "date": m.get("date") or "",
            "file": m.get("file") or "", "downloaded": downloaded}


def start_download():
    """开始下载（后台线程，立即返回 (ok, err)）。只在「有新版本」时可点。"""
    if install_mode() != "setup":
        return False, "只有正式安装包支持在线升级（当前：%s）" % install_mode()
    base = _cfg_url()
    if not base:
        return False, "未配置升级服务器地址"
    with _LOCK:
        kind = _STATE["kind"]
        if kind == "download-progress":
            return False, "已在下载中"
        if kind == "update-downloaded":
            return False, "安装包已下载好了，直接重启安装即可"
        if kind != "update-available":
            return False, "没有可下载的更新（先检查更新）"
    # 下载前把清单再拉一次核对（发行版、文件名、校验值）：检查之后用户可能把升级地址
    # 改成了另一个发布端——不核对就会拿旧状态去新地址下载，下回来的包与状态记的对不上
    try:
        m = _fetch_manifest(base)
    except Exception as e:
        return False, "拿不到发布端的清单，无法开始下载：%s" % str(e)[:150]
    wrong = _edition_mismatch(m)
    changed = (not wrong) and (m.get("file") != _STATE["file"]
                               or str(m.get("sha256") or "") != _STATE["sha256"])
    if wrong or changed:
        with _LOCK:
            _cleanup_staging(_staging_dir(), keep=None)
            _STATE.update(kind="idle", version="", sha256="", file="", size=0,
                          got=0, total=0, err="", edition="")
        return False, wrong or "发布端的清单变了（升级地址或版本变过）——请重新检查更新"
    m = {"version": _STATE["version"], "sha256": _STATE["sha256"],
         "file": _STATE["file"], "size": _STATE["size"], "edition": _manifest_edition(m)}
    _CANCEL.clear()
    _STATE.update(kind="download-progress", got=0, total=int(m["size"] or 0), err="")
    t = threading.Thread(target=_download, args=(base, m), daemon=True, name="fc-update-dl")
    t.start()
    return True, None


def cancel_download():
    _CANCEL.set()
    return True


def _download(base, m):
    """后台下载：分块读、记进度、可取消、sha256 校验、写记录。失败回到「有新版本」。"""
    staging = _staging_dir()
    url = base + urllib.parse.quote(m["file"], safe="/")   # 文件名含中文：URL 必须百分号编码
    dst = os.path.join(staging, m["file"])
    try:
        os.makedirs(staging, exist_ok=True)
        _cleanup_staging(staging, keep=None)
        got = 0
        for attempt in (1, 2):                              # 内网偶发 reset：重试一次
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "frontend-console-updater"})
                with urllib.request.urlopen(req, timeout=60) as r, open(dst + ".part", "wb") as f:
                    total = int(r.headers.get("Content-Length") or 0) or int(m["size"] or 0)
                    _set(total=total)
                    while True:
                        if _CANCEL.is_set():
                            raise KeyboardInterrupt
                        chunk = r.read(1 << 16)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        _set(got=got)
                break
            except Exception:
                got = 0
                _rm(dst + ".part")
                if attempt == 2 or _CANCEL.is_set():
                    raise
                time.sleep(1)
                if _CANCEL.is_set():      # 重试等待期间点了取消：立刻生效
                    raise KeyboardInterrupt
        if _CANCEL.is_set():              # 大包哈希可能几十秒，之前不查取消
            raise KeyboardInterrupt
        if m.get("size") and os.path.getsize(dst + ".part") != int(m["size"]):
            raise ValueError("下载不完整（%d 字节，应为 %d）" % (os.path.getsize(dst + ".part"), int(m["size"])))
        if _sha256(dst + ".part").lower() != str(m["sha256"]).lower():
            raise ValueError("校验失败（sha256 不符）")
        # 刚下载完的安装包（一百多 MB）多半正被安全软件扫描：带上界等。裸调一次失败会
        # 落进下面的清理分支，把大小、校验都过了的包删掉，让用户重下一遍
        from src.app_state import replace_retry
        replace_retry(dst + ".part", dst, budget=_DL_REPLACE_WAIT)
        _write_info(staging, m)
        _set(kind="update-downloaded", got=int(m["size"] or 0), total=int(m["size"] or 0), err="")
    except KeyboardInterrupt:
        _rm(dst + ".part")
        _set(kind="update-available", got=0, total=0, err="")
    except Exception as e:
        _rm(dst + ".part")
        _set(kind="update-available", got=0, total=0, err=str(e)[:200])


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass


def run_update():
    """用户点了「重启以更新」：最终校验安装包，然后起壳的第二实例让它去装。
    返回 (ok, err)。本进程不退出——壳会走正常的优雅退出链（POST /api/quit）。"""
    mode = install_mode()
    if mode == "dev":
        return False, "开发模式（源码运行）不支持自升级"
    if mode == "debug":
        return False, "调试版不支持在线升级（会被正式版原地覆盖）——请用 打包.bat 选 2 重新打包"
    base = _cfg_url()
    if not base:
        return False, "未配置升级服务器地址"
    try:
        m = _fetch_manifest(base)
    except Exception as e:
        # 发布机不在线是常态（代码里其他注释自己说的）——「已下载」的包本地就能
        # 校验：update-info.json 记了文件名 / sha256 / 版本。清单拿不到时退回本地
        # 记录继续（对抗审计 P2：原来已下载也装不了），校验口径不放松。
        m = None
        staging0 = _staging_dir()
        info = _read_info(staging0) if staging0 else None
        if info and info.get("fileName") and info.get("sha256")                 and _ver_tuple(info.get("version")) > _ver_tuple(APP_VERSION):
            p0 = os.path.join(staging0, str(info["fileName"]))
            if os.path.isfile(p0) and                     _sha256(p0).lower() == str(info["sha256"]).lower():
                m = {"file": str(info["fileName"]), "sha256": str(info["sha256"]),
                     "version": str(info.get("version") or ""),
                     "edition": _manifest_edition(info),     # 下载时记下的发行版
                     "size": os.path.getsize(p0)}
        if m is None:
            return False, "获取升级信息失败：%s" % str(e)[:150]
    wrong = _edition_mismatch(m)
    if wrong:
        # 暂存里的包属于另一个发行版（换过发布端之后下的）：不装，一并丢弃
        staging0 = _staging_dir()
        if staging0:
            _rm(os.path.join(staging0, m["file"]))
            _rm(_info_path(staging0))
        _set(kind="idle", err="", edition="")
        return False, wrong
    if _ver_tuple(m.get("version")) <= _ver_tuple(APP_VERSION):
        return False, "已是最新版本（v%s）" % APP_VERSION
    staging = _staging_dir()
    p = os.path.join(staging, m["file"])
    if not os.path.isfile(p):
        # 状态必须回退：卡在 update-downloaded 时前端两个按钮互相顶死（审计 P2）
        _set(kind="update-available", err="")
        return False, "安装包还没下载——先点「下载更新」"
    if not _staged_ok(m, staging) or _sha256(p).lower() != str(m["sha256"]).lower():
        # 安装前的最终校验：宁可重下，不装一个来路不明的可执行文件
        _rm(p)
        _rm(_info_path(staging))
        _set(kind="update-available", err="")
        return False, "安装包校验失败（sha256 不符），已丢弃——请重新下载"
    shell = os.environ.get("FC_SHELL_EXE", "")
    if not shell or not os.path.isfile(shell):
        return False, "找不到壳程序，无法自动安装——请手动运行这个安装包：%s" % p
    # 起壳的第二实例：单实例锁把它转给正在运行的那一个（second-instance），由它校验
    # 路径后「先优雅收尾、再拉起安装器」。本进程不自己拉安装器：那样壳还开着，
    # 安装器会去结束它、后端的清理链也会被截断
    try:
        subprocess.Popen([shell, _INSTALL_FLAG, p], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                         | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    except Exception as e:
        # Popen 失败（壳 exe 被锁等）不能 500 HTML——前端只看到 JSON 解析错误
        return False, "拉起安装器失败：%s" % str(e)[:150]
    return True, None
