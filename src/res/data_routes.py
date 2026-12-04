# -*- coding: utf-8 -*-
"""数据目录查看 / 收纳 / 迁移的路由组（积木 2.0 批 3 从组装根 server.py 下沉回本域）。

- /api/data_dir          数据目录信息（现状、占用、子目录清单）
- /api/data_dir/clean    按天档位清理 / 全部清空（实现在 data_hygiene）
- /api/data_dir/usage    存储占用统计（实现在 data_hygiene）
- /api/data_dir/check    迁移目标预检
- /api/data_dir/migrate  「先复制后切换」的整目录迁移

迁移的防线与铁律（先复制后切换、关键文件严格校验、config 不跟着走）都写在
对应函数的注释里，原文逐字搬运。蓝图不设 url_prefix，URL 与下沉前一致。
"""
import json
import os
import re
import shutil
import threading
import time

from flask import Blueprint, jsonify, request

from src import app_state as _st
from src.app_state import (CMD_LIB_FILE, DATA_DIR, HOME_DIR, _load_config,
                           _save_config, _log_index_cache, _log_index_lock)
from src.core import capability as _cap

data_bp = Blueprint("data_dir", __name__)


# ---- 数据目录管理（顶栏机器人图标点开的设置面板）----
# 数据目录收纳：logs/（串口日志，唯一日志目录）、files/（笔记）、根级 *.json
# （cmdlib.json/retry_config.json 等关键配置——v2.27.1 起自动全量纳入：凡是
# 落在数据目录根的 .json 都是关键配置，迁移时严格校验，新增文件不用改这里）。
# 2026-11-23（用户令）：webview_cache/ 整体移出——那是换壳前旧 WebView2 窗口体
# 的缓存，Electron 壳用自己的 userData、不读也不写它；旧目录已从用户数据目录
# 清除。此处原注释「也迁」与下方「不迁」自相矛盾，随删除一并了结。
# 迁移铁律（用户强调）：迁移前后数据必须都能找到——采用「先复制后切换」而非「先删后搬」：
# 复制全部内容 → 校验大小一致 → 写 config 切换 → 旧目录完整保留不删（用户自查后手动删）。
#
# 【迁移拷什么：不维护清单】（第七轮 R7-3 高危，静默丢数据）
# 此前迁移按一张写死的清单 _DATA_SUBDIRS 复制，复制完 rmtree 整个旧目录。
# 状态目录退役改造把 harness_uploads（会话附件）/harness_ask（问答状态）/
# v4wseq（序号水位）/data_backup（凭据备份）/devtools 都搬进了数据目录，
# 却没人把它们加进清单——于是「在设置里改一次数据目录」= 这些数据静默消失。
# 清单这种东西每加一个目录都要记得更新，迟早会漏。改为**运行时列出数据目录
# 下的全部子目录**，只排除可再生的缓存（_MIGRATE_SKIP）。
_DATA_SUBDIRS = ["logs", "files",
                # v3.5.320（用户需求）：技能数据随数据空间迁移/统计
                "skill_zh", "skill_cache", "skill_exports"]

# 迁移时不拷的子目录：全部可原地重建，丢了不算丢数据。
#   nav  代码跳转索引（ctags/符号库）——文件树右键可重建，上百 MB
_MIGRATE_SKIP = {"nav"}

# 迁移时「拷不动就中止」的根级文件后缀：关键配置（*.json——cmdlib/config/
# 凭据）+ 证书/私钥（web_h2_key.pem 等工具自签 HTTPS 证书）。这些丢了
# 不是「尽力而为」能接受的：私钥复制失败却照常 rmtree 旧目录 = 静默丢失。
#（对抗审计 P2-4；此前只按 .json 判，把私钥排除在了严格校验之外。）
_MIGRATE_STRICT_EXT = (".json", ".pem", ".p12", ".pfx", ".key", ".crt")

# 子目录通道里的「丢了不可恢复」后缀：证书 / 私钥。子目录通道整体是尽力
# 复制（strict 只认 files/），此前子目录内的 .pem/.key 拷失败走 skipped、
# 随后删旧目录 = 私钥静默丢失（2026-11-23 总审计 F3：根级补了、子目录没补）。
# 刻意**不含 .json**：子目录里的 json 多是可重新下载的缓存或普通附件，一个
# 文件被杀软占用就中止整次迁移过于激进——中止面只给真正不可再生的东西。
_MIGRATE_KEYSTORE_EXT = (".pem", ".p12", ".pfx", ".key", ".crt")

def _migrate_subdirs(root):
    """数据目录 root 下**需要随迁移走**的全部子目录名。
    列全部、排除 _MIGRATE_SKIP；不维护清单。目录读不了时退回写死的那几个，
    宁可少拷已知的也不整体放弃。reparse point（联接/符号链接）不拷——
    它指向目录外，拷过去要么把外部数据复制进来，要么断链。"""
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return [s for s in _DATA_SUBDIRS if s not in _MIGRATE_SKIP]
    out = []
    for n in names:
        p = os.path.join(root, n)
        try:
            if not os.path.isdir(p):
                continue
            if n in _MIGRATE_SKIP:
                continue
            if os.path.islink(p) or (getattr(os.stat(p, follow_symlinks=False), "st_file_attributes", 0)
                                     & 0x400):        # FILE_ATTRIBUTE_REPARSE_POINT
                continue
        except OSError:
            continue
        out.append(n)
    return out


def _migrate_skip_rel(sub, rel, fn):
    """子目录里**不随迁**的特定文件：data_backup\\config.json。

    config 的镜像副本家固定在 工具目录\\data\\data_backup（不随数据迁走，
    app_state.CONFIG_BACKUP_FILE），之后只写那一份。若随 data_backup 整个
    子目录拷到新数据目录，那里就多出一份从此不再更新的过期副本——手工
    恢复时拿到的是旧设置。（2026-11-23 评审）"""
    return sub == "data_backup" and rel == "." and fn == "config.json"


def _migrate_root_files(root):
    """数据目录 root 下**需要随迁移走**的全部文件名（不按扩展名筛）。
    （第七轮 R7-3 同类缺口：此前根级只拷 *.json，复制完旧目录被整个删除——
    web_h2_key.pem / web_h2_cert.pem（工具自签 HTTPS 证书）、*.json.bak
    （凭据与 config 的回滚副本）、harness_audit_log.jsonl、harness_trace.jsonl
    等全部静默消失；实测用户数据目录根上有 27 个这样的文件。）
    不拷的只有迁移自身与运行期的临时物：
      *.tmp.<pid>.* / *.fcnew.<pid>   cfg_commit / _replay_file 的半成品
      *.lock                           进程持有的锁文件——拷过去是没人持有的死锁
      .wprobe                          数据目录可写性探针
    reparse point 不拷（同 _migrate_subdirs）。"""
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    out = []
    for n in names:
        p = os.path.join(root, n)
        try:
            if not os.path.isfile(p):
                continue
            if n == ".wprobe" or n.endswith(".lock"):
                continue
            if ".tmp." in n or ".fcnew." in n:
                continue
            # worker 运行期心跳**不随迁移走**（2026-12-01 对抗审计 P2）：它每 10 秒
            # 重写一次，会拖慢尾差阶段（固定点跑满 3 轮）、在迁移预览里被当用户
            # 数据展示；新 worker 重拉后会自己写。tmp 名一起排除。
            if n == "claude_worker.heartbeat" or n.startswith("claude_worker.heartbeat."):
                continue
            # config.json 及其备份**不随数据迁移走**（用户令 2026-11-23：config
            # 永远在 工具目录\data，它是「数据迁到了哪」的唯一记录者）。
            # 迁移时若把它拷进新数据目录，那里就会多出第二份 config——
            # 而它记录的 data_dir 会随每次保存变化，两份很快就不一致。
            if n == "config.json" or n.startswith("config.json."):
                continue
            if os.path.islink(p) or (getattr(os.stat(p, follow_symlinks=False), "st_file_attributes", 0)
                                     & 0x400):        # FILE_ATTRIBUTE_REPARSE_POINT
                continue
        except OSError:
            continue
        out.append(n)
    return out

def _data_root_json_files():
    """数据目录根级 *.json 清单（关键配置，迁移时严格校验逐个比对大小）。"""
    try:
        return [fn for fn in os.listdir(DATA_DIR)
                if fn.lower().endswith(".json")
                and os.path.isfile(os.path.join(DATA_DIR, fn))]
    except Exception:
        return []

@data_bp.route("/api/data_dir")
def api_data_dir_get():
    """查询数据目录现状：当前目录、默认建议、各子目录条目数与总大小（迁移面板展示）。"""
    def _stat(d):
        try:
            entries = os.listdir(d)
        except Exception:
            return {"exists": False, "count": 0, "size": 0}
        size = 0
        for fn in entries:
            try:
                size += os.path.getsize(os.path.join(d, fn))
            except Exception:
                pass
        return {"exists": True, "count": len(entries), "size": size}
    subs = {}
    total = 0
    for s in _DATA_SUBDIRS:
        st_ = _stat(os.path.join(DATA_DIR, s))
        # 只显示真实使用的（用户要求）：不存在的目录与空目录不出现在统计里，
        # 避免面板出现「logs 0 项」这类占位噪音
        if not st_["exists"] or st_["count"] == 0:
            continue
        subs[s] = st_
        total += st_["size"]
    cmdlib = _stat(CMD_LIB_FILE)
    if cmdlib["exists"]:
        subs["cmdlib.json"] = {"exists": True, "count": 1, "size": cmdlib["size"]}
        total += cmdlib["size"]
    # 根级其他关键配置（retry_config.json 等）一并统计（cmdlib 已列不重复）
    for fn in _data_root_json_files():
        if fn == "cmdlib.json":
            continue
        try:
            sz = os.path.getsize(os.path.join(DATA_DIR, fn))
        except OSError:
            continue
        subs[fn] = {"exists": True, "count": 1, "size": sz}
        total += sz
    # dir_total：整个数据目录的真实大小（全量深扫）。2026-11-23 用户令——面板
    # 只显示这一个数。上面的 total 只数了几个子目录和根级 json，和「存储占用」
    # 里的用户数据空间对不上；subdirs/total_size 仍原样返回（迁移预检等处在用）。
    # 60s 缓存（data_hygiene.data_dir_total）；统计不出来回 None——前端显示
    # 「无法统计」，不再把读失败显示成「共 0 B」。
    try:
        from src.res.data_hygiene import data_dir_total as _ddt
        dir_total = _ddt()
    except Exception:
        dir_total = None
    return jsonify({"ok": True, "dir": DATA_DIR,
                    "default": _st._default_data_dir(),
                    "subdirs": subs, "total_size": total,
                    "dir_total": dir_total,
                    "home_anchor": HOME_DIR})

@data_bp.route("/api/data_dir/clean", methods=["POST"])
def api_data_dir_clean():
    """手动清理（v3.5.93 设置→数据目录→存储占用）。body: {target, mode, days?}。
    target ∈ uploads|logs|idx|ask|nav|downloads|dlcache；mode ∈ policy|all|older。
    目标只含衍生数据（附件/日志/索引/提问状态），笔记/命令库/配置不可触达；
    downloads（AI 浏览器下载）是 2026-11-24 用户令指定的唯一删除入口——工具不
    自动删；dlcache（在线安装留下的安装包，2026-12-01）只认 all，安装进行中
    返回 ok:false。
    v3.5.95（轻审R2-5）：非对象 body 显式 400；非法 target/mode 返回
    ok:false——不再「假成功 0 项」。
    older（2026-11-23 / 2026-11-24 用户令，仅串口日志与 AI 浏览器下载）：删除超过
    days 天的旧文件。days 只接受 7 / 30 / 90（data_hygiene 的两个白名单）——不接受
    任意天数（0 天等同绕过确认的全部清空）。"""
    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "err": "参数必须是 JSON 对象"}), 400
    target = str(data.get("target") or "").strip()
    mode = str(data.get("mode") or "").strip()
    from src.res.data_hygiene import (DOWNLOAD_AGE_OPTIONS, LOG_AGE_OPTIONS, _CLEANABLE,
                                  manual_clean)
    days = None
    if mode == "older":
        # 按天数挡位：串口日志（2026-11-23）与 AI 浏览器下载（2026-11-24 用户令）
        age_ok = {"logs": LOG_AGE_OPTIONS, "downloads": DOWNLOAD_AGE_OPTIONS}.get(target)
        if age_ok is None:
            return jsonify({"ok": False, "err": "按天数删除只支持串口日志与 AI 浏览器下载"}), 400
        try:
            days = int(data.get("days"))
        except (TypeError, ValueError):
            days = -1
        if days not in age_ok:
            return jsonify({"ok": False, "err": "天数必须是 %s 之一" % "/".join(
                str(d) for d in age_ok)}), 400
    elif target not in _CLEANABLE or mode not in ("policy", "all"):
        return jsonify({"ok": False, "err": "非法 target/mode"}), 400
    try:
        removed, freed = manual_clean(target, mode, days=days)
    except ValueError as e:
        return jsonify({"ok": False, "err": str(e)}), 400
    return jsonify({"ok": True, "removed": removed, "freed": freed})


@data_bp.route("/api/data_dir/usage")
def api_data_dir_usage():
    """存储感知（v3.5.92 设置→数据目录）：用户数据空间（可迁移 DATA_DIR）/
    工具数据空间（固定 HOME_DIR）/ 附件目录占用与清理策略。目录大的话
    首扫可能秒级，前端按需拉（进设置页才调）。"""
    try:
        from src.res.data_hygiene import usage_stats
        return jsonify({"ok": True, **usage_stats()})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500


# ---- 数据目录迁移/校验的公共防线（a238 第5轮A1：P0-1/P1-1/P1-5）----
# 迁移家族曾用「字符串前缀比对」判嵌套——abspath 不解析 reparse point，
# 目标是当前数据目录的 junction 别名时判定被穿透：复制阶段 dst 解析回源
# 自身、校验恒过，切换后 rmtree 把唯一数据本体删光（全量灭失）。另外
# UNC 目标一次 POST 即把全部凭据/笔记外传 SMB 再删本地原件
_migrate_lock = threading.Lock()   # a238 P1-2：迁移互斥（并发二次迁移删新副本）


def _migrate_target_err(target):
    """迁移目标预检。返回 None=通过，否则错误文案。"""
    if not isinstance(target, str) or not target.strip():
        return "路径无效"
    target = target.strip()
    # UNC / 设备命名空间（\\\\、\\?\\、\\.\\）一律拒：网络路径的删除不经
    # 回收站、凭据会被整体外传（对齐 fileops 家族「UNC 拒」）
    if target.startswith("\\\\") or target.startswith("//"):
        return "不支持网络路径（UNC）作为数据目录"
    drive = os.path.splitdrive(target)[0]
    if drive.startswith("\\\\"):
        return "不支持网络路径（UNC）作为数据目录"
    return None


def _paths_nested(a, b):
    """嵌套判定（realpath 双侧解析）：a/b 任一互为祖先即 True。"""
    try:
        ra, rb = os.path.realpath(a).lower(), os.path.realpath(b).lower()
    except Exception:
        ra, rb = os.path.abspath(a).lower(), os.path.abspath(b).lower()
    return ra.startswith(rb + os.sep) or rb.startswith(ra + os.sep)


@data_bp.route("/api/data_dir/check", methods=["POST"])
def api_data_dir_check():
    """校验候选目录：可创建、可写、不在 C 盘给出提醒但允许（用户自己选的）。
    返回迁移预览：会迁哪些子目录、各多少条目。"""
    data = request.get_json(force=True, silent=True) or {}
    target = (data.get("dir") or "").strip()
    err = _migrate_target_err(target)
    if err:
        return jsonify({"ok": False, "err": err}), 400
    if len(target) < 3 or ":" not in target:
        return jsonify({"ok": False, "err": "路径无效（需绝对路径，如 D:\\前端控制台）"}), 400
    # \\?\C:\... 设备前缀绕 C 盘提醒——剥掉前缀按真实盘符判
    _naked = target[4:] if target.startswith("\\\\?\\") else target
    target = os.path.abspath(target)
    if os.path.realpath(DATA_DIR).lower() == os.path.realpath(target).lower():
        return jsonify({"ok": False, "err": "这就是当前数据目录"}), 400
    # 嵌套判定（a238：realpath 双侧——junction 别名穿透字符串比对是 P0 灭失链第一环）
    if _paths_nested(DATA_DIR, target):
        return jsonify({"ok": False, "err": "目标目录不能与当前数据目录互相嵌套（会导致删除旧目录时连带删除新数据）"}), 400
    # 目标已是 reparse 别名（junction/symlink）：复制会解析回源自身、校验恒过
    try:
        # a245 P2（a238复审）：normcase 双侧——realpath 返回盘上真实大小写，
        # normpath 保留用户输入大小写，直比会把 D:\Data 误判成链接（同 tftp 修法）
        if os.path.exists(target) and \
                os.path.normcase(os.path.realpath(target)) != os.path.normcase(os.path.normpath(target)):
            return jsonify({"ok": False, "err": "目标路径是链接/联接（junction），请填真实目录"}), 400
    except Exception:
        pass
    try:
        os.makedirs(target, exist_ok=True)
    except Exception as e:
        return jsonify({"ok": False, "err": f"无法创建目录: {e}"}), 400
    if not os.access(target, os.W_OK):
        return jsonify({"ok": False, "err": "目录不可写"}), 400
    warnings = []
    if _naked.upper().startswith("C:"):
        warnings.append("目标在 C 盘（数据默认应放其他盘，确认要放 C 盘吗？）")
    preview = []
    # 与实际迁移同一份清单（_migrate_subdirs）：预检说会拷的，迁移必须真拷
    for s in _migrate_subdirs(DATA_DIR):
        src = os.path.join(DATA_DIR, s)
        try:
            n = len(os.listdir(src))
        except Exception:
            n = 0
        if n:   # 与统计口径一致：只列有内容的
            preview.append({"name": s, "count": n})
    # 根级文件：与实际迁移同一份清单（_migrate_root_files）
    for s in _migrate_root_files(DATA_DIR):
        preview.append({"name": s, "count": 1})
    return jsonify({"ok": True, "dir": target, "warnings": warnings, "preview": preview})

@data_bp.route("/api/data_dir/migrate", methods=["POST"])
def api_data_dir_migrate():
    """迁移数据目录到新位置（先复制后切换，失败不切换——数据绝不丢）：
    1. 逐子目录复制（merge 到目标，不覆盖目标已有同名文件）；
    2. 逐文件校验大小一致（校验失败返回 err，不切换）；
    3. 全部通过后写 config.data_dir + 更新运行时（日志目录/笔记目录立即生效）；
    4. 旧目录完整保留，由用户确认后手动删（杜绝「迁移了就找不到了」）。"""
    # 迁移切换要更新本模块按值导入的 DATA_DIR/CMD_LIB_FILE（改 _st 属性不会同步
    # 到 import 绑定），global 声明必须在函数内首次使用前；STATE_DIR/LOG_DIR 的
    # 读端已统一走 _st 属性访问（批 3 审计修复），这里不再造死拷贝
    global DATA_DIR, CMD_LIB_FILE
    import shutil
    data = request.get_json(force=True, silent=True) or {}
    target = (data.get("dir") or "").strip()
    err = _migrate_target_err(target)
    if err:
        return jsonify({"ok": False, "err": err}), 400
    # a238 P1-2：迁移互斥（Flask threaded=True 下 GB 级复制分钟级窗口内，
    # 第二个并发迁移会在中途读到已切换的全局 DATA_DIR，把 A 刚建好的新副本
    # 当旧目录 rmtree）。non-blocking：迁移中直接 409
    if not _migrate_lock.acquire(blocking=False):
        return jsonify({"ok": False, "err": "已有迁移在进行中，请等待完成"}), 409
    try:
        return _do_data_dir_migrate(target)
    finally:
        _migrate_lock.release()


def _mig_copy_atomic(sf, df):
    """a248（a245复审F1）：迁移拷贝 tmp+os.replace 原子化——copy2 直写目标，
    中途失败（磁盘满/杀软锁）留半截文件：首轮好副本被毁 + 下次重试
    exists(df) 跳拷 + 大小校验恒败 = 该目标目录永久迁移死锁。"""
    import shutil
    tmp = "%s.migtmp.%d.%d" % (df, os.getpid(), time.time_ns() % 10**9)
    try:
        shutil.copy2(sf, tmp)
        # 刚拷完的文件可能正被安全软件扫描：带上界等。迁移是成千上万个刚写完的
        # 文件逐个换名，被扫中的概率是累积的；换名一失败，finally 就把拷好的 tmp
        # 删掉——这个文件没迁过去，整个迁移也中断
        _st.replace_retry(tmp, df, budget=_st.REPLACE_WAIT)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _do_data_dir_migrate(target):
    """迁移本体（调用方已持 _migrate_lock）。"""
    global DATA_DIR, CMD_LIB_FILE
    import shutil
    # a238 P1-2：源/旧目录在入口快照一次——中途全局被切（防御纵深）不再影响本次
    src_data_dir = os.path.abspath(DATA_DIR)
    old_data_dir = src_data_dir
    # 要随迁的子目录：入口算一次、复制与尾差补拷共用（R7-3）——列全部、不靠
    # 写死清单；与源目录同一时刻快照，理由同上一行
    mig_subdirs = _migrate_subdirs(src_data_dir)
    if os.path.realpath(target).lower() == os.path.realpath(src_data_dir).lower():
        return jsonify({"ok": False, "err": "目标与当前目录相同"}), 400
    target = os.path.abspath(target)
    # a238 P0-1：嵌套判定 realpath 双侧（junction 别名穿透字符串比对 → rmtree 灭失）
    if _paths_nested(src_data_dir, target):
        return jsonify({"ok": False, "err": "目标目录不能与当前数据目录互相嵌套（会导致删除旧目录时连带删除新数据）"}), 400
    # 目标已是 reparse 别名：复制会解析回源自身、校验恒过（a238 P0-1 第二环）
    try:
        # a245 P2（a238复审）：normcase 双侧比对，防大小写假阳性误拒真实目录
        if os.path.exists(target) and \
                os.path.normcase(os.path.realpath(target)) != os.path.normcase(os.path.normpath(target)):
            return jsonify({"ok": False, "err": "目标路径是链接/联接（junction），请填真实目录"}), 400
    except Exception:
        pass
    try:
        os.makedirs(target, exist_ok=True)
    except Exception as e:
        return jsonify({"ok": False, "err": f"无法创建目录: {e}"}), 400
    if not os.access(target, os.W_OK):
        return jsonify({"ok": False, "err": "目标目录不可写"}), 400
    copied = []
    # a245 P1（a238 复审残留）：迁移窗口起点——复制期间源目录的新写入靠它判定
    t0 = time.time()
    # a250（a247/a248复审F-3）：pass1 判定为"目标预放"的文件集 + 冲突另存失败数
    conflicted = set()
    conflict_errs = 0
    try:
        for s in mig_subdirs:
            src = os.path.join(src_data_dir, s)
            if not os.path.isdir(src):
                continue
            # 分级（用户口径）：cmdlib/笔记 严格校验（必须完整）；其余尽力复制
            strict = (s == "files")
            dst = os.path.join(target, s)
            os.makedirs(dst, exist_ok=True)
            n = 0
            skipped = 0
            conflicts = 0   # a248 F2：目标预放旧版被源当前版保真另存的条数
            # a238 P1-5：walk 剪 reparse point（junction 环挂死/外部树整拷——
            # data_hygiene._files_in 同款剪枝）
            _src_real = os.path.realpath(src)
            for root, dirs, files in os.walk(src, onerror=lambda e: None):
                dirs[:] = [d for d in dirs
                           if os.path.realpath(os.path.join(root, d))
                           .startswith(_src_real + os.sep)]
                rel = os.path.relpath(root, src)
                droot = dst if rel == "." else os.path.join(dst, rel)
                os.makedirs(droot, exist_ok=True)
                for fn in files:
                    if _migrate_skip_rel(s, rel, fn):
                        continue
                    sf, df = os.path.join(root, fn), os.path.join(droot, fn)
                    try:
                        if not os.path.exists(df):   # 不覆盖目标已有文件（目标可能已有数据）
                            _mig_copy_atomic(sf, df)
                        # 校验：大小一致（copy2 保元数据，大小校验足够可靠且快）
                        if os.path.getsize(sf) != os.path.getsize(df):
                            if strict:
                                raise RuntimeError(f"校验失败: {df} 与源大小不一致")
                            # a248（a245复审F2）：目标预放同名旧文件且与源不一致——
                            # 原先静默 skipped，rmtree 后源的当前版被删、目标旧版
                            # 胜出=数据倒退。改为冲突保真：源当前版另存
                            # .migrate-conflict，两边都不丢。
                            # a252（复审F5）：另存失败必须中止——计数后照删旧目录
                            # =该文件当前版全盘无副本（保真承诺在失败路径失效）
                            try:
                                _mig_copy_atomic(sf, df + ".migrate-conflict")
                            except (PermissionError, OSError) as ce:
                                raise RuntimeError(
                                    f"冲突保真另存失败（未切换未删除，数据仍在原处）: {df} {ce}")
                            skipped += 1
                            conflicts += 1
                            conflicted.add(os.path.relpath(sf, src_data_dir))
                            continue
                        n += 1
                    except RuntimeError:
                        if strict or fn.lower().endswith(_MIGRATE_KEYSTORE_EXT):
                            raise   # 笔记内容不一致 / 证书私钥拷坏：迁移失败
                        skipped += 1   # log 单文件异常跳过
                    except (PermissionError, OSError):
                        if not strict and not fn.lower().endswith(_MIGRATE_KEYSTORE_EXT):
                            skipped += 1
                        else:
                            raise
            copied.append({"name": s, "files": n,
                           **({"skipped": skipped} if skipped else {}),
                           **({"conflicts": conflicts} if conflicts else {})})
        # 根级文件：**全部**随迁，不按扩展名筛（R7-3 同类缺口，见
        # _migrate_root_files）。分级不变——*.json（cmdlib/config/凭据等关键
        # 配置）严格校验，大小不一致/拷不动直接判迁移失败、不切换；
        # 其余（证书 pem、*.json.bak 回滚副本、审计 jsonl、各 .log）尽力复制。
        _root_skipped = []
        _root_conflicts = 0
        for s in _migrate_root_files(src_data_dir):
            sf = os.path.join(src_data_dir, s)
            if not os.path.isfile(sf):
                continue
            strict_root = s.lower().endswith(_MIGRATE_STRICT_EXT)
            df = os.path.join(target, s)
            _entry = {"name": s, "files": 1}
            try:
                if not os.path.exists(df):
                    _mig_copy_atomic(sf, df)
                elif os.path.getsize(sf) != os.path.getsize(df):
                    if strict_root:
                        raise RuntimeError(f"校验失败: {df} 与源大小不一致")
                    # 非 json：目标预放了同名且不同的文件——冲突保真，源当前版
                    # 另存（与子目录的非 strict 分支同款），两边都不丢
                    _mig_copy_atomic(sf, df + ".migrate-conflict")
                    _root_conflicts += 1
                    _entry["files"] = 0
                    _entry["conflicts"] = 1
            except RuntimeError:
                raise
            except (PermissionError, OSError) as e:
                if strict_root:
                    raise RuntimeError(
                        f"校验失败: 无法复制 {sf}（{e}）") from e
                _root_skipped.append(s)
                continue
            copied.append(_entry)
        if _root_skipped:
            copied.append({"name": "（根级文件未能复制）", "files": 0,
                           "skipped": len(_root_skipped),
                           "names": list(_root_skipped)})
    except Exception as e:
        return jsonify({"ok": False, "err": f"迁移失败（未切换，数据仍在原处）: {e}",
                        "copied": copied}), 500
    # a244 P1（a238 复审残留）：复制与 rmtree 之间存在分钟级窗口（GB 级数据），
    # 窗口内新写入源目录的文件（保存笔记/追加日志/改 cmdlib）——首轮 walk 已走过
    # 的位置不会重拷，rmtree 却照删 = 新写入被静默删除。rmtree 前二次增量补拷：
    # ctime/mtime 任一 >= t0 的文件覆盖重拷（copy2 保 mtime，首轮已拷的旧文件
    # 不会误判）。固定点收敛最多 3 轮（持续追加的活跃日志容忍尾差）；files/ 与
    # 根级 json 仍严格校验。
    late_total = 0
    try:
        for _catch_round in range(3):
            late = 0
            for s in mig_subdirs:
                src = os.path.join(src_data_dir, s)
                if not os.path.isdir(src):
                    continue
                dst = os.path.join(target, s)
                strict = (s == "files")
                _src_real = os.path.realpath(src)
                for root, dirs, files in os.walk(src, onerror=lambda e: None):
                    dirs[:] = [d for d in dirs
                               if os.path.realpath(os.path.join(root, d))
                               .startswith(_src_real + os.sep)]
                    rel = os.path.relpath(root, src)
                    droot = dst if rel == "." else os.path.join(dst, rel)
                    os.makedirs(droot, exist_ok=True)
                    for fn in files:
                        if _migrate_skip_rel(s, rel, fn):
                            continue
                        sf, df = os.path.join(root, fn), os.path.join(droot, fn)
                        try:
                            st = os.stat(sf)
                        except OSError:
                            continue   # 窗口内又被删：源里已无，随 rmtree 走
                        if max(st.st_ctime, st.st_mtime) < t0:
                            continue   # 窗口前已有：首轮已处理
                        try:
                            # 已补拷到最新（copy2 保 mtime）：本轮无变化，跳过——
                            # 否则窗口内文件 mtime 恒>=t0，固定点永不收敛
                            if os.path.exists(df) and os.path.getsize(df) == st.st_size \
                                    and os.path.getmtime(df) == st.st_mtime:
                                continue
                        except OSError:
                            pass
                        try:
                            # a250（F-3闭环）：df 若是 pass1 判定的目标预放版且窗口内
                            # 源又有新写入——直接覆盖=预放版无副本被毁（与冲突保真
                            # 自相矛盾）。先保真预放版再覆盖
                            if os.path.relpath(sf, src_data_dir) in conflicted and os.path.exists(df):
                                # a252（复审F5）：首轮已保真的 -pre 不再覆盖——
                                # 活跃文件第 2 轮再进此分支时把原件顶掉=保真失效
                                _pre = df + ".migrate-conflict-pre"
                                if not os.path.exists(_pre):
                                    try:
                                        _mig_copy_atomic(df, _pre)
                                    except (PermissionError, OSError):
                                        conflict_errs += 1
                            _mig_copy_atomic(sf, df)   # 窗口内新写入：源是最新意图，原子覆盖
                            late += 1
                            if os.path.getsize(sf) != os.path.getsize(df):
                                raise RuntimeError(f"校验失败: {df} 与源大小不一致")
                        except RuntimeError:
                            if strict or fn.lower().endswith(_MIGRATE_KEYSTORE_EXT):
                                raise
                        except (PermissionError, OSError):
                            if strict or fn.lower().endswith(_MIGRATE_KEYSTORE_EXT):
                                raise
            # 根级文件补拷：与首轮同一份清单（全部文件，不按扩展名筛，R7-3）
            for s in _migrate_root_files(src_data_dir):
                sf = os.path.join(src_data_dir, s)
                if not os.path.isfile(sf):
                    continue
                try:
                    st = os.stat(sf)
                except OSError:
                    continue
                if max(st.st_ctime, st.st_mtime) < t0:
                    continue
                df = os.path.join(target, s)
                try:
                    if os.path.exists(df) and os.path.getsize(df) == st.st_size \
                            and os.path.getmtime(df) == st.st_mtime:
                        continue
                except OSError:
                    pass
                strict_root = s.lower().endswith(_MIGRATE_STRICT_EXT)
                try:
                    _mig_copy_atomic(sf, df)
                except (PermissionError, OSError) as e:
                    if strict_root:
                        raise RuntimeError(f"校验失败: 无法补拷 {sf}（{e}）") from e
                    continue        # 正在被写的日志等：容忍尾差
                late += 1
                if strict_root and os.path.getsize(sf) != os.path.getsize(df):
                    raise RuntimeError(f"校验失败: {df} 与源大小不一致")
            late_total += late
            if not late:
                break
    except Exception as e:
        return jsonify({"ok": False, "err": f"迁移失败（未切换，数据仍在原处）: 增量补拷 {e}",
                        "copied": copied}), 500
    # rmtree 前终检（a238 P0-1 第三环防御纵深）：旧/新目录 realpath 必须互不
    # 相同、互不嵌套——任何一环被绕过都在这里挡住「删除唯一数据本体」
    if os.path.realpath(old_data_dir).lower() == os.path.realpath(target).lower() \
            or _paths_nested(old_data_dir, target):
        return jsonify({"ok": False, "err": "安全校验未通过（新旧目录解析后重合），已取消删除旧目录",
                        "dir": target, "copied": copied, "deleted": False,
                        "old_dir": old_data_dir}), 500
    # 复制校验全过 → 持久化 + 切换运行时
    # 日志目录合一：迁移后固定走新 data/logs（清掉旧 log_dir 配置，只留一个 logs）
    new_log_dir = os.path.join(target, "logs")
    # 【config 不跟着数据走】用户令 2026-11-23：config.json 永远在
    # 工具目录\data，它记录 data_dir（数据迁到了哪）。所以迁移时：
    #   · 不重绑 CONFIG_FILE（它固定）
    #   · 不往新目录拷 config（上方 _migrate_root_files 已排除）
    #   · 只把 config 里的 data_dir 改成新目录
    # 【先落盘、再切换】（2026-11-23 评审）保存必须排在切换运行时与删旧目录
    # **之前**，并且检查结果。旧实现 _save_config 的返回值被丢掉：cfg_commit
    # 失败（读侧 IO 故障 / 「配置骤减」护栏拒绝 / 写失败）时迁移照样往下走、
    # 照样删旧目录并报成功，而 config.data_dir 还是旧目录——下次启动回到
    # 已被删空的旧目录，用户看到的就是「数据没了」。现在失败即中止：数据
    # 仍在原处、未切换（已复制到新目录的副本无害）。
    # 原地改两个键而不是 {**_load_config(), ...}：读侧瞬时失败不会让 cfg
    # 残缺，也就不会误触「配置骤减」护栏。
    def _set_dirs(d):
        d["data_dir"] = target
        d["log_dir"] = new_log_dir
    _ok, _err = _st.cfg_commit(_set_dirs)
    if not _ok:
        return jsonify({"ok": False,
                        "err": "设置保存失败，迁移已中止（未切换，数据仍在原处）：%s"
                               % _err,
                        "dir": target, "copied": copied, "old_dir": old_data_dir}), 500
    # 【worker 重新绑定】（2026-11-23 评审 A）harness / lanzi / proxy /
    # claude_default 的蓝图与凭据写端都在 worker 进程，路径常量按值导入，
    # 下方的补绑够不到它——不重启的话，迁移后到下次重启之间它一直读写
    # 旧目录（旧目录已删 → 从零重建），重启后读到的是新目录里迁移时刻的
    # 快照，这段时间的改动静默回退。这里在删旧目录**之前**让它优雅退出并
    # 等到真退（不再有句柄占着旧目录、不再往旧目录写），重拉交给
    # supervisor：新进程启动即读刚落盘的 config。详见 worker_app.manage_restart。
    # inline（单进程）形态无需重启；worker 不在跑时如实上报，前端提示重启工具。
    try:
        from src import worker_app as _wa
        _worker_restart = _wa.manage_restart()
    except Exception as _e:
        import logging as _lg0
        _lg0.getLogger("server").warning("数据目录迁移:worker 重启失败: %r", _e)
        _worker_restart = "failed"
    # 切换运行时。下方的删除会连旧目录里的东西一起删：旧目录恰好就是
    # 工具目录\data 时（config 的家）走逐项删，config 相关一律留着。
    _st.DATA_DIR = target
    _st.STATE_DIR = target
    _st.LOG_DIR = new_log_dir
    _st.CMD_LIB_FILE = os.path.join(target, "cmdlib.json")
    # 本模块的 DATA_DIR/CMD_LIB_FILE 是 from-import 的按值绑定，改 _st 属性不会同步
    # 过来——同步 _st 之外还要重绑本模块的，二次迁移/GET /api/data_dir 才用新目录
    DATA_DIR = target
    CMD_LIB_FILE = os.path.join(target, "cmdlib.json")
    # STATE_DIR / LOG_DIR 不再造本模块死拷贝：读端全部走 _st 属性（上方已同步）
    try:
        # main 侧能力表现成有 editor/editor_files（editor 插件 provides）：改查表
        _ef = _cap.lookup("editor", "editor_files")   # 能降级（域不在则跳过），按规约用 lookup
        if _ef is not None:                           # 查不到 = 域不在：这条补绑跳过，不靠异常兜底
            _ef.FILES_DIR = os.path.join(target, "files")
            _ef.IMAGES_DIR = os.path.join(_ef.FILES_DIR, "images")
    except Exception:
        pass
    # a238 P1-4：其余按值缓存 DATA_DIR 的模块一并 patch（skills_repo/proxy/
    # hiklink_bot/proxy_usage——此前迁移后写回复活的旧目录，数据精神分裂）
    try:
        # main 侧能力表现成有 harness/skills_repo（harness-browser provides）：改查表
        _sr = _cap.lookup("harness", "skills_repo")   # 同上：可降级，用 lookup
        if _sr is not None:
            _sr.DATA_DIR = target
            _sr._CACHE_DIR = os.path.join(target, "skill_cache")
            _sr._ZH_DIR = os.path.join(target, "skill_zh")
            _sr._EXPORT_DIR = os.path.join(target, "skill_exports")
            # a636（对抗审计 P2-14）：_META_FILE 也是模块级按值固化的路径——
            # 漏了它，迁移后安装记账仍写旧目录：新目录没有账本、旧目录复活，
            # 直接导致更新检测/卸载对账失效。
            _sr._META_FILE = os.path.join(target, "skill_meta.json")
    except Exception:
        pass
    try:
        import src.net.proxy as _px
        _px.DATA_DIR = target
        _px.PROXY_STATE_PATH = os.path.join(target, "proxy_state.json")
    except Exception:
        pass
    # a672：lanzi 的凭据/登录标记路径是模块级按值固化的，迁移目录必须同步。
    # 【形态说明】offload 形态下 lanzi.state / lanzi.bot 实际活在 worker 进程，
    # 这里 patch 的是主进程的模块副本；worker 那份靠上方 manage_restart
    # 重拉新进程解决（新进程启动即读新 config）。这段补绑仍保留：inline
    # 形态靠它，offload 形态是 worker 重拉前的过渡。
    try:
        import src.lanzi.state as _lz
        _lz.CRED_PATH = os.path.join(target, "lanz_credentials.json")
        _lz.MARKS_PATH = os.path.join(target, "lanz_login_marks.json")
    except Exception:
        pass
    try:
        import src.lanzi.bot as _hk
        _hk.DATA_DIR = target
        _hk.SESSION_PATH = os.path.join(target, "hiklink_session.json")
    except Exception:
        pass
    try:
        import src.net.proxy_usage as _pu
        _pu.DATA_DIR = target
        _pu.USAGE_PATH = os.path.join(target, "proxy_usage.json")
    except Exception:
        pass
    # 2026-11-23 退役改造补绑（对抗审计 P4；复审 N1 修正：必须打在**按值
    # 导入的真正写端**上——consts 源头 patch 触达不了 meta.py/routes.py 的
    # 本地绑定）。worker 进程里的那几份同样靠上方 manage_restart 重拉解决。
    import logging as _lg
    try:
        import src.harness.meta as _hm
        _hm._META_FILE = os.path.join(target, "claude_harness.json")
    except Exception as _e:
        _lg.getLogger("server").warning("数据目录迁移:meta._META_FILE 补绑失败: %r", _e)
    try:
        import src.harness.routes as _hr
        _hr._UPLOAD_DIR = os.path.join(target, "harness_uploads")
        _hr._SKILL_ZH_FILE = os.path.join(target, "skill_zh_cache.json")
    except Exception as _e:
        _lg.getLogger("server").warning("数据目录迁移:routes 补绑失败: %r", _e)
    try:
        from src.harness import consts as _hc     # 属性访问型消费者兜底
        _hc._META_FILE = os.path.join(target, "claude_harness.json")
        _hc._UPLOAD_DIR = os.path.join(target, "harness_uploads")
        _hc._SKILL_ZH_FILE = os.path.join(target, "skill_zh_cache.json")
    except Exception as _e:
        _lg.getLogger("server").warning("数据目录迁移:consts 兜底补绑失败: %r", _e)
    try:
        from src.eventlog import store as _es
        _es._WSEQ_DIR = os.path.join(target, "v4wseq")
    except Exception as _e:
        _lg.getLogger("server").warning("数据目录迁移:store._WSEQ_DIR 补绑失败: %r", _e)
    try:
        import src.sys.cred_mirror as _cm
        _cm.BACKUP_DIR = os.path.join(target, "data_backup")
    except Exception as _e:
        _lg.getLogger("server").warning("数据目录迁移:cred_mirror 补绑失败: %r", _e)
    # 日志索引缓存全部失效（路径已变）
    with _log_index_lock:
        _log_index_cache.clear()
    # （config 的 data_dir/log_dir 已在切换之前落盘并校验过——见上方
    #   「先落盘、再切换」；这里不再保存。）
    # ---- 删旧目录前：config 及其备份必须活着 ----
    # config 本体不随数据迁移走（它的家是 工具目录\data）。两种现场：
    # ① 旧数据目录 ≠ 工具目录\data（已迁过一次）：旧目录里可能留着老规则下
    #    产生的 config.json.bak / .bad-*——不迁走但也不能随 rmtree 丢，收回。
    # ② 旧数据目录 **就是** 工具目录\data（用户第一次改数据目录，最常见）：
    #    config.json 本体、.bak、data_backup\config.json 全在被删的目录里！
    #    此时**绝不能 rmtree 整个目录**——那会把刚由 _save_config 写好的
    #    config 本体一起删掉，下次启动读到空配置，用户全部设置消失。
    #    （对抗审计 P0-2 实锤；我之前的沙箱只测了形态①，漏了②。）
    _cfg_home_is_old = _st._same_dir(old_data_dir, _st.TOOL_DATA_DIR)
    if _cfg_home_is_old:
        # 逐项删，config 相关的一律留着：config.json / config.json.* / data_backup\
        _keep = ("config.json", "data_backup")
        for _n in os.listdir(old_data_dir):
            if _n == "config.json" or _n.startswith("config.json.") or _n in _keep:
                continue
            _p = os.path.join(old_data_dir, _n)
            try:
                shutil.rmtree(_p) if os.path.isdir(_p) else os.remove(_p)
            except OSError:
                pass        # 被占用的留着，无害
    else:
        for _n in os.listdir(old_data_dir):
            # 只收真正的备份（.bak / .bad-<时间>），不收垃圾（第八轮审计 R8-5）：
            # .tmp.<pid>.<tid> 是写入半成品，.reject-<ts> 是「配置骤减拒绝写入」
            # 的留证——它们不属于 config 的备份，收进工具目录只会堆垃圾。
            if not (_n == "config.json.bak"
                    or (_n.startswith("config.json.bad-") and ".tmp." not in _n)):
                continue
            _s = os.path.join(old_data_dir, _n)
            if not os.path.isfile(_s):
                continue
            _d = os.path.join(_st.TOOL_DATA_DIR, _n)
            if os.path.exists(_d):
                _d = _d + ".from-old-data-" + time.strftime("%Y%m%d-%H%M%S")
            try:
                shutil.copy2(_s, _d)
            except OSError:
                pass
        # ---- 校验已过（cmdlib/笔记严格校验，log 尽力、缓存仅搬壳），直接删旧目录 ----
        # 用户口径：不要旧目录备份，迁移完自动删。注意（a245复审F5）：被打开句柄
        # 锁定的文件（活跃日志）rmtree 删不掉会残留在旧目录，直到写端重开——
        # ignore_errors 不中断，残留无害但不会自动清理
        shutil.rmtree(old_data_dir, ignore_errors=True)
    # 【最终硬闸】无条件核对：到这里 config 本体必须在。上方保存已成功，正常
    # 路径恒成立；这里兜的是保存之后、删除期间它又没了的意外。全新安装同样
    # 适用——保存那一步会新建，不存在「误拦首次改数据目录」的问题（第八轮
    # 审计 R8-4 担心的场景已由「保存前置且检查结果」从根上消除，不再需要
    # 「迁移前在不在」的前置条件）。
    # 走到这里时运行时**已经切换**、旧目录已删——报错必须如实，不能写
    # 「未完成切换」。
    if not os.path.isfile(os.path.join(_st.TOOL_DATA_DIR, "config.json")):
        return jsonify({"ok": False, "deleted": True,
                        "err": "数据已迁到新目录、旧目录已删除，但工具目录里没有 "
                               "config.json——「数据在哪」没有记下来，下次启动会找不到"
                               "新目录。请立即检查工具目录的 data 文件夹",
                        "dir": target, "copied": copied, "old_dir": old_data_dir,
                        "worker_restart": _worker_restart}), 500
    return jsonify({"ok": True, "dir": target, "copied": copied,
                    "deleted": True, "residual": 0, "late_copies": late_total,
                    **({"conflict_errs": conflict_errs} if conflict_errs else {}),
                    "old_dir": old_data_dir, "note": "旧目录已删除",
                    "worker_restart": _worker_restart})
