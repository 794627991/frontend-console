# -*- coding: utf-8 -*-
"""任务板落盘：一个 Lead 一块板，<数据目录>/team/<Lead 会话 sid>.json。

为什么是文件而不是像 DSH 那样追加进会话日志：DSH 把 team/task 事件写进 Lead 的
会话日志、再从事件流折叠出状态；我们的会话日志是 Claude Code 的 jsonl，写不进去。
任务板也不该跟着某个 CLI 进程的生死走——Lead 与成员跨多轮对话、worker 重启后
都还要它。

整板全量重写（不做增量追加）：上限 256 条任务、流水 200 条，文件 100KB 以内，
读写的成本可以忽略，换来的是「盘上那一块就是全部状态」——不做内存缓存，
每次操作都从盘上读，落盘失败就不会留下「内存变了盘上没变」的中间态。

坏文件的处理照 harness/meta.py：读不出来、结构不对，就从空板起步，并在新板的
流水里记一笔——账本是大家共同的依据，带着错账跑比从空板重来更糟，但坏了这件事
必须有人看得见。

读与写分开：读（load）只认盘上那份，坏了就返回一块只在内存里的重建板，坏文件
原样不动；改名留档（.bad-<时间戳>，不覆盖上一次的坏件）与重写只在写路径
（transact）的锁内做。读接口不动盘——面板两秒一轮的 overview、team_wait 的轮询
都走 load，一个读请求不该有能力改坏别的文件。
因为读路径不再顺手隔离，坏件会一直原样留在盘上，直到有人改板或者负责人会话被删
（discard）：这两种时候都要先把它改名留档。
"""
import json
import logging
import os
import re
import threading
import time

import src.app_state as _st

from . import types as _T

log = logging.getLogger(__name__)

_LOCKS = {}
_LOCKS_GUARD = threading.Lock()
_CORRUPT_SEEN = set()      # 读路径上报过「损坏」的板文件：每个文件只报一次，面板轮询不刷屏

# 板的文件名就是负责人的会话 sid（uuid4().hex）。只许字母数字加 _ -：分隔符、盘符、..
# 一律拒——这个名字会进文件路径，而它的来源可能是请求里的一个串。不设防的话，
# 读一块「不存在的板」就能把别的 .json 当坏件改名、再在原位置写一块空板。
# 结尾用 \Z 不用 $：$ 在末尾换行符之前也算匹配，"abc\n" 会被放行
_RE_ROOT = re.compile(r"[0-9A-Za-z_-]{1,64}\Z")


def _lock_for(root_sid):
    """每块板一把可重入锁。Flask 是多线程的，比较并交换的判定（读 revision →
    改 → 写）必须整段在锁内；不同 Lead 的板互不阻塞。"""
    with _LOCKS_GUARD:
        lk = _LOCKS.get(root_sid)
        if lk is None:
            lk = threading.RLock()
            _LOCKS[root_sid] = lk
        return lk


def forget(root_sid):
    """板删掉以后把锁也放掉，别让表随会话的生灭只增不减。"""
    with _LOCKS_GUARD:
        _LOCKS.pop(root_sid, None)


def board_dir():
    return os.path.join(_st.STATE_DIR, "team")


def valid_root(root_sid):
    return bool(_RE_ROOT.match(str(root_sid if root_sid is not None else "")))


def board_path(root_sid):
    """板文件路径。root_sid 不合法直接抛 TEAM_INVALID_ARGUMENT——调用方拿到的任何
    路径都在 team/ 目录里、文件名不含分隔符。"""
    root_sid = "" if root_sid is None else str(root_sid)
    if not valid_root(root_sid):
        raise _T.TeamError("任务板的会话标识不合法", "TEAM_INVALID_ARGUMENT")
    return os.path.join(board_dir(), "%s.json" % root_sid)


def exists(root_sid):
    return os.path.isfile(board_path(root_sid))


def _quarantine(p, why):
    # 名字带时间戳；同一秒内再坏一次也不许盖掉上一份（每份坏件都是一次找回的机会）
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dst = "%s.bad-%s" % (p, stamp)
    n = 1
    while os.path.exists(dst):
        n += 1
        dst = "%s.bad-%s-%d" % (p, stamp, n)
    try:
        _st.replace_retry(p, dst, budget=_st.REPLACE_WAIT)
        log.error("任务板损坏已隔离：%s → %s（%s）", p, dst, why)
        return True
    except Exception as e:
        log.error("任务板损坏但隔离失败（下次写回会覆盖它）：%s（%s / %s）", p, why, e)
        return False


def _mtime_ms(p):
    """坏件的最后修改时间。重建板上那条「损坏」记它，读多少次都是同一块板。"""
    try:
        return int(os.path.getmtime(p) * 1000)
    except OSError:
        return _T.now_ms()


_READ_TRIES = 8            # 读撞上「刚换上来的板正被别的程序占着」时最多试这么多次
_READ_WAIT = 0.01          # 第一次等多久（秒），之后翻倍、封顶 0.08
_sleep = time.sleep        # 测试替换这一个名字来快进等待——不动进程级的 time.sleep


def _read_text(p):
    """把板文件读成字符串；文件不存在返回 None。
    PermissionError 重试一小会儿：写方刚把新板换上来，安全软件 / 索引正扫着它（默认的
    open 不带 FILE_SHARE_DELETE，被独占持有的那一下打开就是拒绝访问）。写方那一侧有
    replace_retry；读方不等的话，同一瞬间的每一次轮询、每一次工具调用都会白报一个
    「读不出来」。真被占用（权限）重试完照旧抛。"""
    wait = _READ_WAIT
    for i in range(_READ_TRIES):
        try:
            with open(p, "r", encoding="utf-8-sig") as f:
                return f.read()
        except FileNotFoundError:
            return None
        except PermissionError:
            if i == _READ_TRIES - 1:
                raise
            _sleep(wait)
            wait = min(wait * 2, 0.08)


def _read(root_sid):
    """读盘并校验，不写盘。返回 (板, 路径, 损坏原因)：
    合法 → 盘上那份；文件不存在 → 新板；损坏 → 一块只在内存里的重建板（流水里
    记一笔损坏）。读不出来（权限、占用）抛 TEAM_STORE_IO。
    「读不出来」与「坏了」分界：读不出字节 = 不知道盘上是什么，不能当没板（下一次写会
    把它盖掉）；字节读出来了但不是 UTF-8 / 不是合法的板 = 确定是坏件，照损坏处理。"""
    root_sid = "" if root_sid is None else str(root_sid)
    p = board_path(root_sid)
    try:
        raw = _read_text(p)
    except OSError as e:
        raise _T.TeamError("任务板读不出来：%s" % e, "TEAM_STORE_IO")
    except UnicodeDecodeError as e:
        # UnicodeDecodeError 是 ValueError 的子类、不是 OSError：不在这里接住的话 load /
        # transact 直接抛出去，坏件既不隔离留档、板上任何改动也都做不成
        board = _T.new_board(root_sid)
        why = "文件不是 UTF-8 文本（%s）" % e
        _note_corrupt(board, why, at=_mtime_ms(p))
        return board, p, why
    if raw is None:
        return _T.new_board(root_sid), p, ""
    try:
        d = json.loads(raw)
        problems = _T.validate_board(d)
        if not problems and isinstance(d, dict) and d.get("root_sid") != root_sid:
            problems = ["文件里的 root_sid 与文件名对不上"]
        if not problems:
            from . import graph as _G
            try:
                _G.assert_graph_all(d.get("tasks") or [])
            except _T.TeamError as e:
                problems = ["依赖图不对：%s" % e.message]
        if problems:
            raise ValueError("；".join(problems[:4]))
    except ValueError as e:
        board = _T.new_board(root_sid)
        _note_corrupt(board, str(e), at=_mtime_ms(p))
        return board, p, str(e)
    return d, p, ""


def load(root_sid):
    """读板。**只读，不写盘**：文件不存在 = 空板（第一次写之前不落盘）；损坏的板
    返回重建的空板，坏文件原样留在盘上——隔离与重写只在 transact 里做。
    「坏了」每个文件只报一次日志（面板两秒一轮，次次读到的都是同一块坏板）。"""
    board, p, why = _read(root_sid)
    if why and p not in _CORRUPT_SEEN:
        _CORRUPT_SEEN.add(p)
        log.error("任务板损坏，读到的是重建的空板（下一次改动时才把坏件改名留档）：%s（%s）",
                  p, why)
    return board


def _note_corrupt(board, why, at=None):
    board["seq"] += 1
    board["events"].append({"seq": board["seq"], "at": at if at is not None else _T.now_ms(),
                            "kind": "corrupt", "actor": "system", "text": why[:_T.EVENT_TEXT_MAX]})


def save(board):
    """整板原子写（唯一 tmp 名 + 带上界的换名等待）。True = 落盘成功。
    失败只记日志并返回 False，由调用方决定怎么报——任务板的语义是报
    TEAM_TASK_PERSISTENCE_UNCONFIRMED，不是当普通失败吞掉。"""
    p = board_path(board["root_sid"])
    tmp = "%s.%d.%d.tmp" % (p, os.getpid(), threading.get_ident())
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(board, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        _st.replace_retry(tmp, p, budget=_st.REPLACE_WAIT)
        _CORRUPT_SEEN.discard(p)      # 盘上换成了好板：下次再坏还要报得出来
        return True
    except Exception as e:
        log.warning("任务板落盘失败（这次改动没有落盘）：%s", e)
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def transact(root_sid, fn):
    """锁内 读 → 改 → 写。fn(board) 原地改板并返回要交给调用方的东西。
    读到坏板时在这里恢复：坏件改名留档，fn 面对的是重建的空板（流水里带着那条
    「损坏」）。落盘失败抛 TEAM_TASK_PERSISTENCE_UNCONFIRMED：fn 已经改过内存里
    那份临时对象，但盘上还是旧的——不缓存内存态，所以重试是安全的；照 DSH 的
    说法，重试前先读一次。"""
    root_sid = "" if root_sid is None else str(root_sid)
    with _lock_for(root_sid):
        board, p, why = _read(root_sid)
        if why:
            # 隔离失败也往下走：下面的 save 会覆盖坏件，日志里已经说过
            _quarantine(p, why)
            _CORRUPT_SEEN.discard(p)
            # 「坏过」这一笔先落盘，再执行 fn：fn 是校验没过就抛的（建任务参数不对之类），
            # 攒到最后一起写的话，坏件已经改名、日志已经记了，板上那条损坏流水却跟着
            # 没保存的内存板一起丢——之后再读到的就是一块「从没坏过」的空板
            if not save(board):
                raise _T.TeamError(
                    "任务板损坏后重建的那一份没有确认落盘，这次改动没有做；重试前先读一次任务板",
                    "TEAM_TASK_PERSISTENCE_UNCONFIRMED", {"root_sid": root_sid, "rev": board["rev"]})
        result = fn(board)
        if not save(board):
            raise _T.TeamError(
                "任务板的这次改动没有确认落盘（盘上可能还是旧的），重试前先读一次任务板",
                "TEAM_TASK_PERSISTENCE_UNCONFIRMED", {"root_sid": root_sid, "rev": board["rev"]})
        return result


def remove(root_sid):
    """删板文件（Lead 会话被删时连带）。文件不在也算成功。"""
    forget(root_sid)
    try:
        os.remove(board_path(root_sid))
        return True
    except FileNotFoundError:
        return False
    except OSError as e:
        log.warning("任务板删除失败：%s", e)
        return False


def discard(root_sid):
    """负责人会话被删时删板。盘上那份是坏件时先改名留档再删——每份坏件都是一次找回的
    机会，删会话不该把它直接销毁（读路径是纯读的，坏件平时一直原样留在盘上）。
    留不成也照删：用户要删的是这个会话。返回与 remove 相同。"""
    root_sid = "" if root_sid is None else str(root_sid)
    with _lock_for(root_sid):
        _board, p, why = _read(root_sid)
        if why:
            _quarantine(p, why)
            _CORRUPT_SEEN.discard(p)
            # 留成档了板文件就已经不在；没留成（改名失败）坏件还在原地，照删
            remove(root_sid)
            return True
        return remove(root_sid)
