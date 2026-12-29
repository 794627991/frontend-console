# -*- coding: utf-8 -*-
"""数据目录查看 / 收纳 / 迁移的路由组。

- /api/data_dir          数据目录信息（现状、占用、子目录清单）
- /api/data_dir/clean    按天档位清理 / 全部清空（实现在 data_hygiene）
- /api/data_dir/usage    存储占用统计（实现在 data_hygiene）
- /api/data_dir/check    迁移目标预检
- /api/data_dir/migrate  「先复制后切换」的整目录迁移

迁移的防线与铁律（先复制后切换、关键文件严格校验、config 不跟着走）写在
对应函数的注释里。蓝图不设 url_prefix。
"""
import json
import os
import re
import shutil
import stat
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
# （凡是落在数据目录根的 .json 都算关键配置，迁移时严格校验，新增文件不用改这里）。
# 迁移铁律（用户强调）：迁移前后数据必须都能找到——采用「先复制后切换」而非「先删后搬」：
# 复制全部内容 → 校验大小一致 → 写 config 切换 → 都成了才删旧目录（迁完自动删，不要旧目录
# 备份；config 的家与 ZCode 的家固定在工具目录，不随迁也不删）。
#
# 【迁移拷什么：不维护清单】迁移按运行时列出的数据目录全部子目录拷
# （只排除可再生的缓存 _MIGRATE_SKIP，与家在工具目录、不随迁的 _MIGRATE_STAY），
# 绝不按写死清单——清单每加一个目录都要记得更新，漏一个就是那次迁移静默丢数据。
_DATA_SUBDIRS = ["logs", "files",
                # 技能数据（用户需求）：随数据空间迁移/统计
                "skill_zh", "skill_cache", "skill_exports"]

# 迁移时不拷的子目录：全部可原地重建，丢了不算丢数据。
#   nav  代码跳转索引（ctags/符号库）——文件树右键可重建，上百 MB
_MIGRATE_SKIP = {"nav"}

# 迁移时不拷、清旧目录时也不删的子目录：家固定在 工具目录\data，与 config.json 同款不随
# 数据目录走（卸载重装还在）。与 _MIGRATE_SKIP 不是一回事——那边丢了能原地重建，这边不能
# 丢也不能搬（用户拍板「数据目录迁移排除 zcode 目录（不拷、不删）」）：
#   zcode  ZCode 基座的家：会话库、带明文密钥的 provider 配置、会话私有 home。拷去新数据
#          目录等于留下一份再没有人清的明文密钥副本；从工具目录删掉等于丢掉全部会话的历史
_MIGRATE_STAY = ("zcode",)

# 迁移时「拷不动就中止」的根级文件后缀：关键配置（*.json——cmdlib/config/
# 凭据）+ 证书/私钥（web_h2_key.pem 等工具自签 HTTPS 证书）。这些丢了
# 不是「尽力而为」能接受的：私钥复制失败却照常 rmtree 旧目录 = 静默丢失。
_MIGRATE_STRICT_EXT = (".json", ".pem", ".p12", ".pfx", ".key", ".crt")

# 子目录通道里的「丢了不可恢复」后缀：证书 / 私钥。子目录通道整体是尽力
# 复制（strict 只认 files/），私钥拷失败必须中止——根级有严格校验、子目录
# 也要同等待遇，否则私钥会随删旧目录静默丢失。
# 刻意**不含 .json**：子目录里的 json 多是可重新下载的缓存或普通附件，一个
# 文件被杀软占用就中止整次迁移过于激进——中止面只给真正不可再生的东西。
_MIGRATE_KEYSTORE_EXT = (".pem", ".p12", ".pfx", ".key", ".crt")


# ---- 与工具目录 data 的嵌套判定 ----
# TOOL_DATA_DIR（工具目录\data）是 config.json 与 ZCode 的家所在：不随数据目录走，更不能被
# 迁移当成「可迁、可删的数据」。数据目录跟它套在一起（一方是另一方的上级或下级）的两个方向
# 都不行：上级（工具目录本身、安装目录的上一级这类）——迁移把它整个拷走再 rmtree，工具目录
# 连 config.json、ZCode 的会话库一起没了；下级（data\zcode 这类工具目录 data 的子目录）——
# 数据文件灌进去，迁走时整个删掉。所以预检、迁移入口、终检、清旧目录四处都按同一条判
# （_overlaps_tool_data）；只是「等于它」不算——把数据迁回默认目录是允许的。
# 判据的实现只有一份，在 app_state（path_is_ancestor / same_real_dir / is_drive_root /
# overlaps_tool_data）：启动时拒收 config 里手改坏的 data_dir 要在 app_state 的导入期用它，
# 那时业务域还没加载，那边反过来 import 不了这里。下面几个名字只是转一手，调用点与用例
# 换桩都认这几个名字。

def _is_ancestor(ancestor, child):
    """见 app_state.path_is_ancestor。"""
    return _st.path_is_ancestor(ancestor, child)


def _same_real(a, b):
    """见 app_state.same_real_dir。"""
    return _st.same_real_dir(a, b)


def _holds_tool_data(path):
    """path 就是工具目录的 data，或套着它（是它的上级）。"""
    return _same_real(path, _st.TOOL_DATA_DIR) or _is_ancestor(path, _st.TOOL_DATA_DIR)


def _overlaps_tool_data(path):
    """path 与工具目录的 data（TOOL_DATA_DIR）套在一起：一方是另一方的上级或下级。同一个目录
    不算（把数据迁回默认目录是允许的）。"""
    return _st.overlaps_tool_data(path)


def _tool_data_target_err():
    return ("目标不能是工具目录、它的上级，也不能在工具目录的 data 里面（config.json 与 "
            "ZCode 的会话数据固定在那里，不随数据目录走）。要迁回默认请填：%s" % _st.TOOL_DATA_DIR)


def _tool_data_source_err(old_data_dir):
    return ("当前数据目录与工具目录套在一起（%s），不能从这里迁移：迁移会把它整个当成数据拷走"
            "再删掉，config.json 与 ZCode 的会话数据就在里面。请先把 config.json 里的 data_dir "
            "改成一个独立的目录（如 %s），重启工具后再迁移" % (old_data_dir, _st.TOOL_DATA_DIR))


def _is_drive_root(path):
    """path 是不是盘符根（E:\\ 这一层）。数据目录不能设在盘符根上：整个盘的顶层文件夹都成了
    数据目录的「子目录」，迁走时会被当成数据拷走、再 rmtree 盘符根。"""
    return _st.is_drive_root(path)


def _drive_root_target_err(target):
    return ("目标不能是盘符根（%s）：迁进去之后下一次迁走，会把整个盘的顶层文件夹都当成数据拷走、"
            "再删掉。请改填这块盘下面一个专门放数据的目录" % target)


def _drive_root_source_err(old_data_dir):
    return ("当前数据目录是盘符根（%s），不能从这里迁移：迁移会把整个盘的顶层文件夹都当成数据"
            "拷走，再删掉。请先把数据挪进这块盘下面一个专门放数据的目录，再把 config.json 里的 "
            "data_dir 改成它，重启工具后再迁移" % old_data_dir)


# ---- 哪些条目算「本工程的」——只用来认「不是本工程的」，不用来定拷什么 ----
# 迁移拷什么仍然不维护清单（见上）。但有两件事必须分得清一个目录里有没有不是本工程的东西：
# 目标目录非空且含非本工程内容时拒迁——数据目录得是本工程专属的目录，否则下一次迁走就把用户
# 自己的文件夹当成数据拷走、删掉；旧目录里有不认识的条目时删不得。认法取保守，认不全的后果是
# 「拒」或「不删」，都在安全的一侧：
#   目录  只认本工程自己会建的那几个名字。出处：各模块往 DATA_DIR / STATE_DIR / LOG_DIR 下拼
#         路径的地方（app_state 的 DEFAULT_LOG_DIR / DOWNLOAD_DIRNAME，editor、harness、
#         eventlog、skills_repo、vcs、cred_mirror 各自的目录常量）与 app_state 说明里点到的
#         启动必建目录
#   根级文件  按类型认：首段扩展名是配置 / 日志 / 证书一类的就算——数据目录根级的 *.json 本工程
#         一律当关键配置（见上），日志、证书、缓存、锁同理；用户自己的东西多是别的类型
#         （文档、表格、图片），或者在自己的文件夹里
_TOOL_DATA_DIRS = frozenset((
    "logs", "files", "skill_zh", "skill_cache", "skill_exports", "nav", "zcode", "data_backup",
    "harness_uploads", "harness_ask", "v4wseq", "journal", "ai_browser", "serial_logs",
    "download", "vcs_tmp", "vcs_discard_snapshots", "webview_cache", "save_backup",
))
_TOOL_FILE_EXTS = frozenset((
    "json", "jsonl", "log", "pem", "key", "crt", "p12", "pfx", "cache", "lock", "heartbeat", "seen",
    "wprobe",
))
# 迁移结果里最多点名多少个没拷成的 / 不认识的条目（其余只给总数）
_LEFT_SHOWN = 200


def _is_tool_file_name(name):
    """根级文件名像不像本工程写的：看首段扩展名（config.json.bak-… 看 json，x.log.seen 看 log）。"""
    _, _, rest = name.partition(".")
    return bool(rest) and rest.split("-", 1)[0].split(".", 1)[0].lower() in _TOOL_FILE_EXTS


def _stat_here(p):
    """os.stat；条目已经不在了返回 None，别的错照抛——不许把「stat 不出来」当成「不存在」：拷贝时
    被别的进程独占着句柄的条目，到删除时多半已经放得开，当成不存在就等于静默丢。"""
    try:
        return os.stat(p)
    except FileNotFoundError:
        return None


def _lstat_here(p):
    """os.stat(follow_symlinks=False)；条目已经不在了返回 None，别的错照抛（同 _stat_here）。"""
    try:
        return os.stat(p, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _note_problem(problems, path, err):
    """把「这个路径没读出来」记给调用方；没给清单的调用方只要尽力而为的结果，不记。"""
    if problems is not None:
        problems.append((path, err))


def _cannot_list(old_data_dir, problem):
    """连当前数据目录都列不出来时的迁移中止响应（未切换，数据仍在原处）：不知道有什么，就没法说
    「都拷走了」，更不能删。"""
    p, e = problem
    return jsonify({"ok": False, "deleted": False, "old_dir": old_data_dir,
                    "err": "无法列出当前数据目录（%s），迁移中止（未切换，数据仍在原处）：%s" % (p, e)}), 500


def _foreign_entries(root, known=(), problems=None):
    """root 顶层里不是本工程的条目名。known 是这一次迁移自己要写进去的名字（从旧目录带过来的
    那一些），也认。root 还不存在 / 读不了时返回空：预检与入口不归这里拦，后面建目录、复制时自会报；
    迁移本体给了 problems——删旧目录前连旧目录都列不出来，就中止。"""
    try:
        names = sorted(os.listdir(root))
    except OSError as e:
        _note_problem(problems, root, e)
        return []
    out = []
    for n in names:
        if n in known or n in _TOOL_DATA_DIRS:
            continue
        if os.path.isdir(os.path.join(root, n)) or not _is_tool_file_name(n):
            out.append(n)
    return out


def _foreign_target_err(target, names):
    shown = "、".join(names[:8]) + ("…" if len(names) > 8 else "")
    return ("目标目录里已经有不是本工程数据的东西（%d 项）：%s。数据目录得是本工程专属的目录，"
            "否则下一次迁走会把这些一起当成数据搬走、删掉。请换一个空目录，或专门放数据的目录"
            % (len(names), shown))


def _migrate_subdirs(root, problems=None):
    """数据目录 root 下**需要随迁移走**的全部子目录名。
    列全部、排除 _MIGRATE_SKIP 与 _MIGRATE_STAY；就是工具目录 data、或套着它的子目录也不列
    （数据目录被设成工具目录或其上级时，那一层不是数据——config.json 与 ZCode 的家在里面）；
    不维护清单。reparse point（联接/符号链接）不拷——它指向目录外，拷过去要么把外部数据复制
    进来，要么断链。
    root 列不出来、某个条目 stat 不出来（不是「已经不在了」）：给了 problems 就记进去，怎么办
    由调用方定——迁移据此不删旧目录；没给的（预检的预览、认目标里的非本工程条目）只求一份尽力
    而为的清单，root 列不出来时退回写死的那几个，宁可少拷已知的也不整体放弃。"""
    skip = _MIGRATE_SKIP.union(_MIGRATE_STAY)
    try:
        names = sorted(os.listdir(root))
    except OSError as e:
        _note_problem(problems, root, e)
        return [s for s in _DATA_SUBDIRS if s not in skip]
    out = []
    for n in names:
        p = os.path.join(root, n)
        try:
            st, lnk = _stat_here(p), _lstat_here(p)
        except OSError as e:
            _note_problem(problems, p, e)
            continue
        if st is None or lnk is None or not stat.S_ISDIR(st.st_mode):
            continue
        if n in skip or _holds_tool_data(p):
            continue
        if stat.S_ISLNK(lnk.st_mode) or (getattr(lnk, "st_file_attributes", 0) & 0x400):
            continue        # FILE_ATTRIBUTE_REPARSE_POINT
        out.append(n)
    return out


def _migrate_skip_rel(sub, rel, fn):
    """子目录里**不随迁**的特定文件：data_backup\\config.json。

    config 的镜像副本家固定在 工具目录\\data\\data_backup（不随数据迁走，
    app_state.CONFIG_BACKUP_FILE），之后只写那一份。若随 data_backup 整个
    子目录拷到新数据目录，那里就多出一份从此不再更新的过期副本——手工
    恢复时拿到的是旧设置。"""
    return sub == "data_backup" and rel == "." and fn == "config.json"


def _migrate_root_files(root, problems=None):
    """数据目录 root 下**需要随迁移走**的全部文件名（不按扩展名筛）。
    根级不只 *.json：web_h2_key.pem / web_h2_cert.pem（工具自签 HTTPS 证书）、
    *.json.bak（凭据与 config 的回滚副本）、审计与跟踪的 jsonl、各 .log
    都在根上，按扩展名筛会把这些静默漏掉。
    不拷的只有迁移自身与运行期的临时物：
      *.tmp.<pid>.* / *.fcnew.<pid>   cfg_commit / _replay_file 的半成品
      *.lock                           进程持有的锁文件——拷过去是没人持有的死锁
      .wprobe                          数据目录可写性探针
    reparse point 不拷（同 _migrate_subdirs）。
    root 列不出来、某个条目 stat 不出来：同 _migrate_subdirs——给了 problems 就记进去。"""
    try:
        names = sorted(os.listdir(root))
    except OSError as e:
        _note_problem(problems, root, e)
        return []
    out = []
    for n in names:
        p = os.path.join(root, n)
        try:
            st, lnk = _stat_here(p), _lstat_here(p)
        except OSError as e:
            _note_problem(problems, p, e)
            continue
        if st is None or lnk is None or not stat.S_ISREG(st.st_mode):
            continue
        if n == ".wprobe" or n.endswith(".lock"):
            continue
        if ".tmp." in n or ".fcnew." in n:
            continue
        # worker 运行期心跳**不随迁移走**：它每 10 秒重写一次，会拖慢
        # 尾差阶段（固定点跑满 3 轮）、在迁移预览里被当用户数据展示；
        # 新 worker 重拉后会自己写。tmp 名一起排除。
        if n == "claude_worker.heartbeat" or n.startswith("claude_worker.heartbeat."):
            continue
        # config.json 及其备份**不随数据迁移走**（用户拍板：config
        # 永远在 工具目录\data，它是「数据迁到了哪」的唯一记录者）。
        # 迁移时若把它拷进新数据目录，那里就会多出第二份 config——
        # 而它记录的 data_dir 会随每次保存变化，两份很快就不一致。
        if n == "config.json" or n.startswith("config.json."):
            continue
        if stat.S_ISLNK(lnk.st_mode) or (getattr(lnk, "st_file_attributes", 0) & 0x400):
            continue        # FILE_ATTRIBUTE_REPARSE_POINT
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
    # dir_total：数据目录里随迁移走的那部分的大小（全量深扫，用户令：面板只显示这一个数），与
    # 「存储占用」里的用户数据空间同一口径——固定在工具目录 data 的 ZCode 的家、config 及备份不算，
    # 它们算那一栏里的工具数据空间。
    # 上面的 total 只数了几个子目录和根级 json，和它对不上；subdirs/total_size 仍原样返回
    # （迁移预检等处在用）。
    # 60s 缓存（data_hygiene.data_dir_total）；统计不出来回 None——前端显示
    # 「无法统计」，不再把读失败显示成「共 0 B」。
    try:
        from src.res.data_hygiene import data_dir_total as _ddt
        dir_total = _ddt()
    except Exception:
        dir_total = None
    # 启动时 config 记的 data_dir 被拒收过（盘符根 / 与工具目录的 data 套在一起）：原样带出去。
    # 导入期的日志没人看得见，这里是用户能知道「数据目录为什么回了默认」的地方
    return jsonify({"ok": True, "dir": DATA_DIR,
                    "default": _st._default_data_dir(),
                    "subdirs": subs, "total_size": total,
                    "dir_total": dir_total,
                    "home_anchor": HOME_DIR,
                    **({"rejected_dir": _st.DATA_DIR_REJECTED} if _st.DATA_DIR_REJECTED else {})})

@data_bp.route("/api/data_dir/clean", methods=["POST"])
def api_data_dir_clean():
    """手动清理（设置→数据目录→存储占用）。body: {target, mode, days?}。
    target ∈ uploads|logs|idx|ask|nav|downloads|dlcache；mode ∈ policy|all|older。
    目标只含衍生数据（附件/日志/索引/提问状态），笔记/命令库/配置不可触达；
    downloads（AI 浏览器下载）是用户令指定的唯一删除入口——工具不自动删；
    dlcache（在线安装留下的安装包）只认 all，安装进行中返回 ok:false。
    非对象 body 显式 400；非法 target/mode 返回 ok:false——不「假成功 0 项」。
    older（仅串口日志与 AI 浏览器下载，用户令）：删除超过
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
        # 按天数挡位：串口日志与 AI 浏览器下载（均用户令）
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
    """存储感知（设置→数据目录）：用户数据空间（数据目录里随迁移走的部分）/
    工具数据空间（固定在工具目录 data：ZCode 的家、config 及备份）/ 附件目录占用与
    清理策略。两栏怎么分在 data_hygiene.usage_stats。目录大的话
    首扫可能秒级，前端按需拉（进设置页才调）。"""
    try:
        from src.res.data_hygiene import usage_stats
        return jsonify({"ok": True, **usage_stats()})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500


# ---- 数据目录迁移/校验的公共防线 ----
# 嵌套判定必须 realpath 双侧解析：字符串前缀比对会被 reparse point 穿透——
# 目标是当前数据目录的 junction 别名时，复制阶段 dst 解析回源自身、
# 校验恒过，切换后 rmtree 把唯一数据本体删光（全量灭失）。UNC 目标一律拒：
# 一次 POST 即把全部凭据/笔记外传 SMB 再删本地原件
_migrate_lock = threading.Lock()   # 迁移互斥（并发二次迁移删新副本）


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
    """嵌套判定（realpath 双侧解析）：a/b 任一互为祖先即 True（盘符根也算，见 _is_ancestor）。"""
    return _is_ancestor(a, b) or _is_ancestor(b, a)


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
    # 目标、当前数据目录与工具目录的 data 套在一起：都不能当数据目录（见 _overlaps_tool_data）
    if _overlaps_tool_data(target):
        return jsonify({"ok": False, "err": _tool_data_target_err()}), 400
    if _overlaps_tool_data(DATA_DIR):
        return jsonify({"ok": False, "err": _tool_data_source_err(DATA_DIR)}), 400
    # 盘符根不能当数据目录（两头都是）；目标里已经有不是本工程的东西也不迁进去——见 _is_drive_root
    # 与 _foreign_entries
    if _is_drive_root(target):
        return jsonify({"ok": False, "err": _drive_root_target_err(target)}), 400
    if _is_drive_root(DATA_DIR):
        return jsonify({"ok": False, "err": _drive_root_source_err(DATA_DIR)}), 400
    # 嵌套判定：realpath 双侧——junction 别名穿透字符串比对会直通 rmtree 灭失链
    if _paths_nested(DATA_DIR, target):
        return jsonify({"ok": False, "err": "目标目录不能与当前数据目录互相嵌套（会导致删除旧目录时连带删除新数据）"}), 400
    # 目标里已经有不是本工程的东西：不迁进去。迁回工具目录的 data 不查（那里都是本工程的）
    if not _same_real(target, _st.TOOL_DATA_DIR):
        foreign = _foreign_entries(target, _migrate_subdirs(DATA_DIR) + _migrate_root_files(DATA_DIR))
        if foreign:
            return jsonify({"ok": False, "err": _foreign_target_err(target, foreign)}), 400
    # 目标已是 reparse 别名（junction/symlink）：复制会解析回源自身、校验恒过
    try:
        # normcase 双侧——realpath 返回盘上真实大小写，normpath 保留用户输入
        # 大小写，直比会把 D:\Data 误判成链接（同 tftp 修法）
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
    4. 都成了才删旧目录（用户口径：不要旧目录备份，迁完自动删）。旧目录就是工具目录 data
       时逐项删，config 与 ZCode 的家留着。有文件没拷成、或旧目录里有不是本工程的条目时
       整个旧目录留着，返回里点名（not_copied / foreign）。
    目标或旧目录与工具目录 data 套在一起、是盘符根，或目标里已经有不是本工程的东西：入口就拒。"""
    # 迁移切换要更新本模块按值导入的 DATA_DIR/CMD_LIB_FILE（改 _st 属性不会同步
    # 到 import 绑定），global 声明必须在函数内首次使用前；STATE_DIR/LOG_DIR 的
    # 读端已统一走 _st 属性访问，这里不再造死拷贝
    global DATA_DIR, CMD_LIB_FILE
    import shutil
    data = request.get_json(force=True, silent=True) or {}
    target = (data.get("dir") or "").strip()
    err = _migrate_target_err(target)
    if err:
        return jsonify({"ok": False, "err": err}), 400
    # 迁移互斥（Flask threaded=True 下 GB 级复制分钟级窗口内，
    # 第二个并发迁移会在中途读到已切换的全局 DATA_DIR，把 A 刚建好的新副本
    # 当旧目录 rmtree）。non-blocking：迁移中直接 409
    if not _migrate_lock.acquire(blocking=False):
        return jsonify({"ok": False, "err": "已有迁移在进行中，请等待完成"}), 409
    try:
        return _do_data_dir_migrate(target)
    finally:
        _migrate_lock.release()


def _mig_copy_atomic(sf, df):
    """迁移拷贝 tmp+os.replace 原子化——copy2 直写目标，中途失败（磁盘满/
    杀软锁）会留半截文件：首轮好副本被毁 + 下次重试 exists(df) 跳拷 +
    大小校验恒败 = 该目标目录永久迁移死锁。"""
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


def _remove_old_data_dir(old_data_dir):
    """迁移的收尾：删旧数据目录，返回删没删（False = 没动它）。固定在 工具目录\\data 的东西
    不随数据迁走，更不能被这一步删掉——config 与它的备份、ZCode 的家（_MIGRATE_STAY）。两种现场：
    ① 旧数据目录 ≠ 工具目录\\data（已经迁过一次）：旧目录里可能留着老规则下产生的
       config.json.bak / .bad-*——不迁走但也不能随 rmtree 丢，先收回工具目录；其余连同
       旧目录整个删。旧目录里若有 zcode，不是 ZCode 现在的家（家在工具目录）：不随迁，
       随旧目录一起清掉——带明文密钥的旧物，留着没有人管。
    ② 旧数据目录 **就是** 工具目录\\data（用户第一次改数据目录，最常见）：config.json
       本体、.bak、data_backup\\config.json、ZCode 的家全在被删的目录里！此时**绝不能
       rmtree 整个目录**——那会把刚由 _save_config 写好的 config 本体一起删掉，下次启动
       读到空配置，用户全部设置消失。逐项删，固定在这儿的几样一律留着。
    旧目录与工具目录的 data 套在一起（它是工具目录或其上级，或它在工具目录 data 里面）、或是
    盘符根时，两种现场都不能按常规删：迁移入口与终检都拒得了这种迁移，这里再核一次是纵深——
    这个函数以后还会被别处调。"""
    if _overlaps_tool_data(old_data_dir) or _is_drive_root(old_data_dir):
        return False
    if not _st._same_dir(old_data_dir, _st.TOOL_DATA_DIR):
        for name in os.listdir(old_data_dir):
            # 只收真正的备份（.bak / .bad-<时间>），不收垃圾：
            # .tmp.<pid>.<tid> 是写入半成品，.reject-<ts> 是「配置骤减拒绝写入」
            # 的留证——它们不属于 config 的备份，收进工具目录只会堆垃圾。
            if not (name == "config.json.bak"
                    or (name.startswith("config.json.bad-") and ".tmp." not in name)):
                continue
            src = os.path.join(old_data_dir, name)
            if not os.path.isfile(src):
                continue
            dst = os.path.join(_st.TOOL_DATA_DIR, name)
            if os.path.exists(dst):
                dst = dst + ".from-old-data-" + time.strftime("%Y%m%d-%H%M%S")
            try:
                shutil.copy2(src, dst)
            except OSError:
                pass
        # 校验已过（cmdlib/笔记严格校验，log 尽力、缓存仅搬壳），直接删旧目录。
        # 用户口径：不要旧目录备份，迁移完自动删。被打开句柄锁定的文件（活跃日志）
        # rmtree 删不掉会残留在旧目录，直到写端重开——ignore_errors 不中断，残留无害
        # 但不会自动清理
        shutil.rmtree(old_data_dir, ignore_errors=True)
        # 删后复核：有被占用的文件残留时不能回报「已删除」——如实说 False，让结果里点名残留
        return not os.path.exists(old_data_dir)
    # 逐项删，固定在工具目录的一律留着：config.json / config.json.* 与 _MIGRATE_STAY
    keep = ("config.json", "data_backup") + _MIGRATE_STAY
    for name in os.listdir(old_data_dir):
        if name == "config.json" or name.startswith("config.json.") or name in keep:
            continue
        path = os.path.join(old_data_dir, name)
        try:
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        except OSError:
            pass        # 被占用的留着，无害
    try:
        return not any(n not in keep and n != "config.json" and not n.startswith("config.json.")
                       for n in os.listdir(old_data_dir))
    except OSError:
        return False


def _migrate_entry_err(src_data_dir, target):
    """迁移入口的拒绝理由（None = 放行）。判据与预检 api_data_dir_check 同一套：接口可以不经预检
    直接调，这里少一条那一条就形同虚设。放行时目标已顺手建出来（与预检一致）。"""
    if os.path.realpath(target).lower() == os.path.realpath(src_data_dir).lower():
        return "目标与当前目录相同"
    target = os.path.abspath(target)
    if _overlaps_tool_data(target):
        return _tool_data_target_err()
    if _overlaps_tool_data(src_data_dir):
        return _tool_data_source_err(src_data_dir)
    if _is_drive_root(target):
        return _drive_root_target_err(target)
    if _is_drive_root(src_data_dir):
        return _drive_root_source_err(src_data_dir)
    if _paths_nested(src_data_dir, target):
        return "目标目录不能与当前数据目录互相嵌套（会导致删除旧目录时连带删除新数据）"
    # 目标里已经有不是本工程的东西：不迁进去。迁回工具目录的 data 不查（那里都是本工程的）
    if not _same_real(target, _st.TOOL_DATA_DIR):
        foreign = _foreign_entries(target, _migrate_subdirs(src_data_dir) + _migrate_root_files(src_data_dir))
        if foreign:
            return _foreign_target_err(target, foreign)
    # 目标已是 reparse 别名：复制会解析回源自身、校验恒过
    try:
        # normcase 双侧比对，防大小写假阳性误拒真实目录
        if os.path.exists(target) and \
                os.path.normcase(os.path.realpath(target)) != os.path.normcase(os.path.normpath(target)):
            return "目标路径是链接/联接（junction），请填真实目录"
    except Exception:
        pass
    try:
        os.makedirs(target, exist_ok=True)
    except Exception as e:
        return "无法创建目录: %s" % e
    if not os.access(target, os.W_OK):
        return "目标目录不可写"
    return None


def _walk_carry(root, problems):
    """os.walk 的一份，首轮拷贝、尾差补拷与删旧目录前的对账共用：列不出某个目录时把 (目录, 异常)
    记进 problems 再往下走——不许无声跳过，跳过的目录下面一个文件都不会被访问，「没拷成不删旧
    目录」的账就漏了这一层；剪掉指向目录外的 reparse point（junction 环挂死 / 外部树整拷——
    data_hygiene._files_in 同款剪枝）。"""
    def _onerror(e):
        problems.append((getattr(e, "filename", None) or root, e))

    walk = os.walk(root, onerror=_onerror)
    real = os.path.realpath(root)
    while True:
        try:
            dirpath, dirnames, filenames = next(walk)
        except StopIteration:
            return
        except OSError as e:        # 列目录之外的那一步没读出来：这一棵往下的也没人看了
            problems.append((getattr(e, "filename", None) or root, e))
            return
        dirnames[:] = [d for d in dirnames
                       if os.path.realpath(os.path.join(dirpath, d))
                       .startswith(real + os.sep)]
        yield dirpath, dirnames, filenames


def _must_copy(strict, fn):
    """这个文件是不是「拷不动就中止迁移」的那一类：严格目录（files/）里的，或证书 / 私钥。"""
    return strict or fn.lower().endswith(_MIGRATE_KEYSTORE_EXT)


def _rel_name(path, src_data_dir):
    """path 相对旧目录的路径；path 就是旧目录本身时给它的目录名（点名时不给「.」）。"""
    rel = os.path.relpath(path, src_data_dir)
    return rel if rel != "." else (os.path.basename(path) or path)


def _note_dirs(problems, strict, left, src_data_dir):
    """一次 walk 里列不出来的目录：严格目录下直接抛（迁移失败、不切换），其余记进没拷成的。"""
    for d, e in problems:
        if strict:
            raise RuntimeError(f"无法列出目录: {d}（{e}）")
        left.append(_rel_name(d, src_data_dir))


def _root_problems(problems, src_data_dir, left):
    """数据目录根级的读不出来：整层列不出来、或关键配置（*.json 与证书私钥）stat 不出来，直接抛
    （说不清有没有漏掉关键配置，迁移失败、不切换）；普通文件 stat 不出来，记进没拷成的。"""
    for p, e in problems:
        at_root = os.path.normcase(os.path.dirname(p)) == os.path.normcase(src_data_dir)
        name = os.path.basename(p)
        if not at_root or name.lower().endswith(_MIGRATE_STRICT_EXT):
            raise RuntimeError(f"无法访问数据目录的根级条目: {p}（{e}）")
        left.append(name)


def _copy_root_files(src_data_dir, target, left, conflicted):
    """首轮的根级文件：**全部**随迁，不拷目标已有的同名文件，其余不按扩展名筛（见 _migrate_root_files）。
    分级不变——*.json（cmdlib / 凭据等关键配置）与证书私钥严格校验，目标预放了不同的同名文件、拷不动
    都直接判迁移失败；其余（*.json.bak 回滚副本、审计 jsonl、各 .log）尽力复制，拷不过去的记进 left，
    目标预放了不同的同名文件时源当前版另存（冲突保真），名字记进 conflicted。返回拷贝记录。
    根级读不出来的处理见 _root_problems。"""
    copied, skipped = [], []
    problems = []
    for s in _migrate_root_files(src_data_dir, problems):
        sf, df = os.path.join(src_data_dir, s), os.path.join(target, s)
        strict_root = s.lower().endswith(_MIGRATE_STRICT_EXT)
        entry = {"name": s, "files": 1}
        try:
            if _stat_here(df) is None:
                _mig_copy_atomic(sf, df)
            elif os.path.getsize(sf) != os.path.getsize(df):
                if strict_root:
                    raise RuntimeError(f"校验失败: {df} 与源大小不一致")
                # 非 json：目标预放了同名且不同的文件——冲突保真，源当前版
                # 另存（与子目录的非 strict 分支同款），两边都不丢
                _mig_copy_atomic(sf, df + ".migrate-conflict")
                entry.update(files=0, conflicts=1)
                conflicted.add(s)      # 尾差补拷覆盖它之前要先保真预放版（_keep_target_copy）
        except RuntimeError:
            raise
        except (PermissionError, OSError) as e:
            if strict_root:
                raise RuntimeError(f"校验失败: 无法复制 {sf}（{e}）") from e
            skipped.append(s)
            continue
        copied.append(entry)
    _root_problems(problems, src_data_dir, skipped)
    if skipped:
        copied.append({"name": "（根级文件未能复制）", "files": 0,
                       "skipped": len(skipped), "names": list(skipped)})
    left.extend(skipped)
    return copied


def _copy_first_pass(src_data_dir, target, mig_subdirs, copied, conflicted):
    """首轮拷贝：要随迁的子目录逐个整棵拷（并进目标，不覆盖目标已有的同名文件），根级文件全拷。
    拷贝记录追加进 copied、目标预放旧版被判冲突的文件（相对旧目录的路径）追加进 conflicted，没拷成
    的（同一种路径）作为返回值。严格的那一类出任何错直接抛，调用方判迁移失败、不切换；其余尽力复制，
    拷不过去的记下来——它只留在旧目录里，旧目录删不得。
    列不出来的目录、stat 不出来的条目同样记（路径就是那个目录 / 条目）；files/ 下的直接抛。"""
    left = []
    for s in mig_subdirs:
        src, dst = os.path.join(src_data_dir, s), os.path.join(target, s)
        strict = (s == "files")        # 分级（用户口径）：笔记严格校验（必须完整）；其余尽力复制
        try:
            here = _stat_here(src)
        except OSError as e:
            _note_dirs([(src, e)], strict, left, src_data_dir)
            continue
        if here is None or not stat.S_ISDIR(here.st_mode):
            continue                  # 列完清单就不在了：没有东西可拷
        os.makedirs(dst, exist_ok=True)
        n = skipped = conflicts = 0   # conflicts：目标预放旧版被源当前版保真另存的条数
        problems = []
        for root, _dirs, files in _walk_carry(src, problems):
            rel = os.path.relpath(root, src)
            droot = dst if rel == "." else os.path.join(dst, rel)
            os.makedirs(droot, exist_ok=True)
            for fn in files:
                if _migrate_skip_rel(s, rel, fn):
                    continue
                sf, df = os.path.join(root, fn), os.path.join(droot, fn)
                try:
                    if _stat_here(df) is None:     # 不覆盖目标已有文件（目标可能已有数据）
                        _mig_copy_atomic(sf, df)
                    # 校验：大小一致（copy2 保元数据，大小校验足够可靠且快）
                    if os.path.getsize(sf) != os.path.getsize(df):
                        if strict:
                            raise RuntimeError(f"校验失败: {df} 与源大小不一致")
                        # 目标预放同名旧文件且与源不一致：静默跳过的话
                        # rmtree 后源的当前版被删、目标旧版胜出=数据倒退。
                        # 冲突保真：源当前版另存 .migrate-conflict，两边都不丢。
                        # 另存失败必须中止——计数后照删旧目录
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
                    if _must_copy(strict, fn):
                        raise   # 笔记内容不一致 / 证书私钥拷坏：迁移失败
                    skipped += 1   # log 单文件异常跳过
                    left.append(os.path.relpath(sf, src_data_dir))
                except (PermissionError, OSError):
                    if not _must_copy(strict, fn):
                        skipped += 1
                        left.append(os.path.relpath(sf, src_data_dir))
                    else:
                        raise
        skipped += len(problems)
        _note_dirs(problems, strict, left, src_data_dir)
        copied.append({"name": s, "files": n,
                       **({"skipped": skipped} if skipped else {}),
                       **({"conflicts": conflicts} if conflicts else {})})
    copied.extend(_copy_root_files(src_data_dir, target, left, conflicted))
    return left


def _crosscheck_target(src_data_dir, target, mig_subdirs):
    """删旧目录前的新旧对账：按「要随迁」的同一套规则把旧目录再走一遍，新目录里没有对应文件的、
    这次列不出来的目录，都返回（相对旧目录的路径）。前两步的记账再细也是「相信自己没漏」，这一步
    看的是结果——有一样对不上，调用方就不删旧目录。files/ 下列不出来直接抛；根级读不出来的处理
    见 _root_problems。"""
    out = []
    for s in mig_subdirs:
        src, dst = os.path.join(src_data_dir, s), os.path.join(target, s)
        problems = []
        for root, _dirs, files in _walk_carry(src, problems):
            rel = os.path.relpath(root, src)
            droot = dst if rel == "." else os.path.join(dst, rel)
            for fn in files:
                if not _migrate_skip_rel(s, rel, fn) \
                        and _stat_here(os.path.join(droot, fn)) is None:
                    out.append(os.path.relpath(os.path.join(root, fn), src_data_dir))
        _note_dirs(problems, s == "files", out, src_data_dir)
    problems = []
    for s in _migrate_root_files(src_data_dir, problems):
        if _stat_here(os.path.join(target, s)) is None:
            out.append(s)
    _root_problems(problems, src_data_dir, out)
    return out


def _keep_target_copy(df, rel, conflicted):
    """尾差补拷要覆盖 df 之前，先把目标的预放版另存 .migrate-conflict-pre。只对首轮判定过「目标预放了
    同名旧文件、与源不一致」的做（conflicted——源当前版那时已另存 .migrate-conflict）：窗口内源又写入
    时直接覆盖，预放版就全盘无副本，与冲突保真自相矛盾。首轮之后已经存过的 -pre 不再覆盖：活跃文件
    下一轮再进这里时会把原件顶掉=保真失效。
    读不出来不许当成不存在（_stat_here，不用 exists）：df 读不出来当成「目标里没有」就跳过保真直接
    覆盖，-pre 读不出来当成「还没存过」就再拷一份把它顶掉；读不出来照抛，由调用方记进没拷成的。
    返回保真另存失败的次数（0 / 1）：另存失败不拦后面的覆盖——预放版在目标里，留着旧目录救不回它。"""
    if rel not in conflicted or _stat_here(df) is None:
        return 0
    pre = df + ".migrate-conflict-pre"
    if _stat_here(pre) is not None:
        return 0
    try:
        _mig_copy_atomic(df, pre)
    except (PermissionError, OSError):
        return 1
    return 0


def _copy_late_changes(src_data_dir, target, mig_subdirs, conflicted, t0):
    """尾差补拷：把复制期间（t0 之后）旧数据目录里新写入或改动过的文件再拷一遍到新目录。
    返回 (补拷的文件数, 冲突保真另存失败数, 没拷成的——相对旧目录的路径)。

    复制与删除之间存在分钟级窗口（GB 级数据）：窗口内新写入旧目录的文件（保存笔记 / 追加日志 /
    改 cmdlib）首轮 walk 已走过的位置不会重拷，删旧目录却照删 = 新写入被静默删除。
    ctime / mtime 任一 >= t0 的文件覆盖重拷（copy2 保 mtime，首轮已拷的旧文件不会误判）。
    固定点收敛最多 3 轮（持续追加的活跃日志容忍尾差）；files/ 与根级 json 仍严格校验。
    非严格的那一类拷不过去不中止，但要点名记下来：这样的文件只留在旧目录里，旧目录删不得。
    这一轮列不出来的目录、stat 不出来的文件同样记进去——它们这一轮没人看，不能当成「没有变化」；
    files/ 下的目录、根级条目读不出来直接抛（严格）。"""
    late_total = 0
    conflict_errs = 0
    left = []
    for _catch_round in range(3):
        late = 0
        for s in mig_subdirs:
            src, dst = os.path.join(src_data_dir, s), os.path.join(target, s)
            strict = (s == "files")
            problems = []
            for root, _dirs, files in _walk_carry(src, problems):
                rel = os.path.relpath(root, src)
                droot = dst if rel == "." else os.path.join(dst, rel)
                os.makedirs(droot, exist_ok=True)
                for fn in files:
                    if _migrate_skip_rel(s, rel, fn):
                        continue
                    sf, df = os.path.join(root, fn), os.path.join(droot, fn)
                    try:
                        st = os.stat(sf)
                    except FileNotFoundError:
                        continue       # 窗口内又被删：源里已无
                    except OSError:
                        if _must_copy(strict, fn):
                            raise
                        left.append(os.path.relpath(sf, src_data_dir))
                        continue
                    if max(st.st_ctime, st.st_mtime) < t0:
                        continue       # 窗口前已有：首轮已处理
                    try:
                        # 已补拷到最新（copy2 保 mtime）：本轮无变化，跳过——
                        # 否则窗口内文件 mtime 恒>=t0，固定点永不收敛
                        if os.path.exists(df) and os.path.getsize(df) == st.st_size \
                                and os.path.getmtime(df) == st.st_mtime:
                            continue
                    except OSError:
                        pass
                    try:
                        # 先保真目标预放版再覆盖（见 _keep_target_copy）：直接覆盖=预放版无副本被毁
                        conflict_errs += _keep_target_copy(
                            df, os.path.relpath(sf, src_data_dir), conflicted)
                        _mig_copy_atomic(sf, df)   # 窗口内新写入：源是最新意图，原子覆盖
                        late += 1
                        if os.path.getsize(sf) != os.path.getsize(df):
                            raise RuntimeError(f"校验失败: {df} 与源大小不一致")
                    except RuntimeError:
                        if _must_copy(strict, fn):
                            raise
                        left.append(os.path.relpath(sf, src_data_dir))
                    except (PermissionError, OSError):
                        if _must_copy(strict, fn):
                            raise
                        left.append(os.path.relpath(sf, src_data_dir))
            _note_dirs(problems, strict, left, src_data_dir)
        # 根级文件补拷：与首轮同一份清单（全部文件，不按扩展名筛）
        problems = []
        for s in _migrate_root_files(src_data_dir, problems):
            sf = os.path.join(src_data_dir, s)
            strict_root = s.lower().endswith(_MIGRATE_STRICT_EXT)
            try:
                st = os.stat(sf)
            except FileNotFoundError:
                continue
            except OSError as e:
                if strict_root:
                    raise RuntimeError(f"校验失败: 无法补拷 {sf}（{e}）") from e
                left.append(s)         # 正在被写的日志等：容忍尾差——记下来，旧目录删不得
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
            try:
                conflict_errs += _keep_target_copy(df, s, conflicted)   # 根级与子目录同一份保真
                _mig_copy_atomic(sf, df)
            except (PermissionError, OSError) as e:
                if strict_root:
                    raise RuntimeError(f"校验失败: 无法补拷 {sf}（{e}）") from e
                left.append(s)         # 正在被写的日志等：容忍尾差——记下来，旧目录删不得
                continue
            late += 1
            if strict_root and os.path.getsize(sf) != os.path.getsize(df):
                raise RuntimeError(f"校验失败: {df} 与源大小不一致")
        _root_problems(problems, src_data_dir, left)
        late_total += late
        if not late:
            break
    return late_total, conflict_errs, sorted(set(left))


def _commit_new_dirs(target, new_log_dir):
    """把「数据迁到了哪」落进 config，返回 cfg_commit 的 (成没成, 错误)。
    原地改两个键而不是 {**_load_config(), ...}：读侧瞬时失败不会让 cfg 残缺，也就不会误触
    「配置骤减」护栏。写成了，启动时那份「config 里的 data_dir 被拒收」的现场就此作废——
    config 这时记下的已经是一个迁得走的目录，不再往外带。"""
    def _set_dirs(d):
        d["data_dir"] = target
        d["log_dir"] = new_log_dir
    ok, err = _st.cfg_commit(_set_dirs)
    if ok:
        _st.DATA_DIR_REJECTED = None
    return ok, err


def _rebind_store_and_cred_mirror(target):
    """数据目录迁移后重绑事件存储高水位目录与凭据镜像目录（都走能力表，域不在即跳过）。"""
    import logging as _lg
    try:
        _es = _cap.lookup("eventlog", "store")
        if _es is not None:
            _es._WSEQ_DIR = os.path.join(target, "v4wseq")
        else:
            _lg.getLogger("server").warning(
                "数据目录迁移:eventlog/store 能力未登记，_WSEQ_DIR 补绑跳过")
    except Exception as _e:
        _lg.getLogger("server").warning("数据目录迁移:store._WSEQ_DIR 补绑失败: %r", _e)
    try:
        _cm = _cap.lookup("sys", "cred_mirror")
        if _cm is not None:
            _cm.BACKUP_DIR = os.path.join(target, "data_backup")
        else:
            _lg.getLogger("server").warning(
                "数据目录迁移:sys/cred_mirror 能力未登记，BACKUP_DIR 补绑跳过")
    except Exception as _e:
        _lg.getLogger("server").warning("数据目录迁移:cred_mirror 补绑失败: %r", _e)


def _do_data_dir_migrate(target):
    """迁移本体（调用方已持 _migrate_lock）。"""
    global DATA_DIR, CMD_LIB_FILE
    # 源/旧目录在入口快照一次——中途全局被切（防御纵深）不再影响本次
    src_data_dir = os.path.abspath(DATA_DIR)
    old_data_dir = src_data_dir
    # 入口的拒绝理由与预检同一套。拒了就一个字不拷：旧目录是工具目录或其上级时，拷本身
    # 就是把 config.json 与 ZCode 的会话库（连同密钥）复制出去
    err = _migrate_entry_err(src_data_dir, target)
    if err:
        return jsonify({"ok": False, "err": err, "old_dir": old_data_dir, "deleted": False}), 400
    target = os.path.abspath(target)
    # 要随迁的子目录：入口算一次，首轮、尾差补拷与删旧目录前的对账共用——列全部、不靠写死清单；
    # 与源目录同一时刻快照，理由同上一行。数据目录这一层都列不出来就中止（见 _cannot_list）；
    # 某个顶层条目 stat 不出来，记进没拷成的
    unreadable = []
    mig_subdirs = _migrate_subdirs(src_data_dir, unreadable)
    if any(_same_real(p, src_data_dir) for p, _e in unreadable):
        return _cannot_list(old_data_dir, unreadable[0])
    # 没拷成的（相对旧目录的路径：文件，或列不出来 / stat 不出来的目录与条目）与旧目录里不是本工程
    # 的条目：有一样，旧目录就删不得
    left_behind = [_rel_name(p, src_data_dir) for p, _e in unreadable]
    unreadable = []
    foreign = _foreign_entries(old_data_dir, (), unreadable)
    if unreadable:
        return _cannot_list(old_data_dir, unreadable[0])
    # 迁移窗口起点——复制期间源目录的新写入靠它判定
    t0 = time.time()
    copied = []
    # pass1 判定为"目标预放"的文件集
    conflicted = set()
    try:
        left_behind += _copy_first_pass(src_data_dir, target, mig_subdirs, copied, conflicted)
    except Exception as e:
        return jsonify({"ok": False, "err": f"迁移失败（未切换，数据仍在原处）: {e}",
                        "copied": copied}), 500
    # 复制与 rmtree 之间存在分钟级窗口（GB 级数据）：窗口内新写入源目录的文件也得带到新目录
    # 去（为什么、怎么收敛见 _copy_late_changes）。补拷时拷不过去的同样记账
    try:
        late_total, conflict_errs, late_left = _copy_late_changes(
            src_data_dir, target, mig_subdirs, conflicted, t0)
    except Exception as e:
        return jsonify({"ok": False, "err": f"迁移失败（未切换，数据仍在原处）: 增量补拷 {e}",
                        "copied": copied}), 500
    left_behind += late_left
    # 删旧目录前对一遍账（见 _crosscheck_target）：前两步的记账漏了什么，这一步看结果
    try:
        left_behind += _crosscheck_target(src_data_dir, target, mig_subdirs)
    except Exception as e:
        return jsonify({"ok": False, "err": f"迁移失败（未切换，数据仍在原处）: 删旧目录前对账 {e}",
                        "copied": copied}), 500
    left_behind = sorted(set(left_behind))
    # rmtree 前终检（防御纵深）：旧/新目录 realpath 必须互不
    # 相同、互不嵌套，旧目录也不能与工具目录的 data 套在一起、不能是盘符根——前面任何一环
    # 被绕过都在这里挡住「删除唯一数据本体」「删除工具目录」「删除整个盘」
    if os.path.realpath(old_data_dir).lower() == os.path.realpath(target).lower() \
            or _paths_nested(old_data_dir, target) or _overlaps_tool_data(old_data_dir) \
            or _is_drive_root(old_data_dir):
        return jsonify({"ok": False,
                        "err": "安全校验未通过（新旧目录解析后重合，旧目录与工具目录的 data "
                               "套在一起，或旧目录是盘符根），已取消删除旧目录",
                        "dir": target, "copied": copied, "deleted": False,
                        "old_dir": old_data_dir}), 500
    # 复制校验全过 → 持久化 + 切换运行时
    # 日志目录合一：迁移后固定走新 data/logs（清掉旧 log_dir 配置，只留一个 logs）
    new_log_dir = os.path.join(target, "logs")
    # 【config 不跟着数据走】（用户拍板）：config.json 永远在
    # 工具目录\data，它记录 data_dir（数据迁到了哪）。所以迁移时：
    #   · 不重绑 CONFIG_FILE（它固定）
    #   · 不往新目录拷 config（上方 _migrate_root_files 已排除）
    #   · 只把 config 里的 data_dir 改成新目录
    # 【先落盘、再切换】保存必须排在切换运行时与删旧目录**之前**，并且检查
    # 结果：cfg_commit 失败（读侧 IO 故障 / 「配置骤减」护栏拒绝 / 写失败）
    # 时若照样往下走，会删掉旧目录而 config.data_dir 还指着它——下次启动
    # 回到已被删空的旧目录，用户看到的就是「数据没了」。失败即中止：数据
    # 仍在原处、未切换（已复制到新目录的副本无害）。
    _ok, _err = _commit_new_dirs(target, new_log_dir)
    if not _ok:
        return jsonify({"ok": False,
                        "err": "设置保存失败，迁移已中止（未切换，数据仍在原处）：%s"
                               % _err,
                        "dir": target, "copied": copied, "old_dir": old_data_dir}), 500
    # 【worker 重新绑定】harness / 内网域 / proxy /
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
    # 其余按值缓存 DATA_DIR 的模块一并 patch（skills_repo/proxy/proxy_usage
    # ——漏一个就是迁移后写回复活的旧目录，数据精神分裂）
    try:
        # main 侧能力表现成有 harness/skills_repo（harness-browser provides）：改查表
        _sr = _cap.lookup("harness", "skills_repo")   # 同上：可降级，用 lookup
        if _sr is not None:
            _sr.DATA_DIR = target
            _sr._CACHE_DIR = os.path.join(target, "skill_cache")
            _sr._ZH_DIR = os.path.join(target, "skill_zh")
            _sr._EXPORT_DIR = os.path.join(target, "skill_exports")
            # _META_FILE 也是模块级按值固化的路径——漏了它，迁移后安装记账
            # 仍写旧目录：新目录没有账本、旧目录复活，更新检测/卸载对账失效
            _sr._META_FILE = os.path.join(target, "skill_meta.json")
    except Exception:
        pass
    try:
        import src.net.proxy as _px
        _px.DATA_DIR = target
        _px.PROXY_STATE_PATH = os.path.join(target, "proxy_state.json")
    except Exception:
        pass
    # 可裁剪域的补绑走登记：各域模块（现为内网域的凭据 / 登录标记 / 机器人会话
    # 文件）导入时向 app_state 登记自己的改绑回调，这里只调登记过的——不逐个
    # import 域（那是编译期绑定，删得掉目录删不掉 import；域不在就没有登记）。
    # 【形态说明】offload 形态下那些模块实际活在 worker 进程，这里改的是本进程里
    # 已加载的副本；worker 那份靠上方 manage_restart 重拉新进程解决（新进程启动
    # 即读新 config）。inline 形态全在一个进程里，靠它。
    _st.run_data_dir_rebinds(target)
    try:
        import src.net.proxy_usage as _pu
        _pu.DATA_DIR = target
        _pu.USAGE_PATH = os.path.join(target, "proxy_usage.json")
    except Exception:
        pass
    # harness 路径的补绑：必须打在**按值导入的真正写端**上——consts 源头
    # patch 触达不了 meta.py/routes.py 的本地绑定。worker 进程里的那几份
    # 同样靠上方 manage_restart 重拉解决。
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
    _rebind_store_and_cred_mirror(target)
    # 日志索引缓存全部失效（路径已变）
    with _log_index_lock:
        _log_index_cache.clear()
    # （config 的 data_dir/log_dir 已在切换之前落盘并校验过——见上方
    #   「先落盘、再切换」；这里不再保存。）
    # ---- 删旧目录：config 及其备份、ZCode 的家必须还活着（两种现场见函数说明）----
    # 有文件没拷成，或旧目录里有不是本工程的条目：整个旧目录留着——拷不过去的、不认识的，
    # 不能靠 rmtree 来「处理」。返回里点名，让用户自己处理
    removed = not left_behind and not foreign and _remove_old_data_dir(old_data_dir)
    # 【最终硬闸】无条件核对：到这里 config 本体必须在。上方保存已成功，正常
    # 路径恒成立；这里兜的是保存之后、删除期间它又没了的意外。全新安装同样
    # 适用——保存那一步会新建，不存在「误拦首次改数据目录」的问题
    # （「保存前置且检查结果」已从根上保证删除前 config 是刚写好的）。
    # 走到这里时运行时**已经切换**、旧目录已按上面的规则删了或留着——报错必须如实，不能写
    # 「未完成切换」。
    if not os.path.isfile(os.path.join(_st.TOOL_DATA_DIR, "config.json")):
        return jsonify({"ok": False, "deleted": removed,
                        "err": "数据已迁到新目录、旧目录已按规则处理，但工具目录里没有 "
                               "config.json——「数据在哪」没有记下来，下次启动会找不到"
                               "新目录。请立即检查工具目录的 data 文件夹",
                        "dir": target, "copied": copied, "old_dir": old_data_dir,
                        "worker_restart": _worker_restart}), 500
    return jsonify({"ok": True, "dir": target, "copied": copied,
                    "deleted": removed, "residual": 0, "late_copies": late_total,
                    **({"conflict_errs": conflict_errs} if conflict_errs else {}),
                    "old_dir": old_data_dir,
                    **({"not_copied": left_behind[:_LEFT_SHOWN], "not_copied_total": len(left_behind)}
                       if left_behind else {}),
                    **({"foreign": foreign[:_LEFT_SHOWN], "foreign_total": len(foreign)} if foreign else {}),
                    "note": _old_dir_note(removed, bool(left_behind), bool(foreign), _old_dir_residual(old_data_dir, left_behind, foreign, removed)),
                    "worker_restart": _worker_restart})


def _old_dir_residual(old_data_dir, left_behind, foreign, removed):
    """旧目录本该删（没漏拷、没外来条目）却没删成、目录还在：被占用的文件留着（残留）。"""
    return not left_behind and not foreign and not removed and os.path.exists(old_data_dir)


def _old_dir_note(removed, has_left, has_foreign, residual=False):
    """迁移结果里说旧目录怎么处理了的那句话。"""
    if removed:
        return "旧目录已删除"
    if residual:
        return "旧目录还有被占用的文件没删掉（残留）——关掉占用它的程序后可手动删除"
    if has_left or has_foreign:
        return "旧目录没有删（%s）——请核对后手动处理" % "、".join(
            text for text, hit in (("有文件没能复制到新目录", has_left),
                                   ("里面有不是本工程的条目", has_foreign)) if hit)
    return "旧目录与工具目录的 data 套在一起，或是盘符根，没有删"
