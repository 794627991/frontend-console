# -*- coding: utf-8 -*-
"""任务板落盘：一个 Lead 一块板，<数据目录>/team/<Lead 会话 sid>.json。

为什么是文件而不是像 DSH 那样追加进会话日志：DSH 把 team/task 事件写进 Lead 的
会话日志、再从事件流折叠出状态；我们的会话日志是 Claude Code 的 jsonl，写不进去。
任务板也不该跟着某个 CLI 进程的生死走——Lead 与成员跨多轮对话、worker 重启后
都还要它。

整板全量重写（不做增量追加）：上限 256 条任务、流水 200 条，文件 100KB 以内，
读写的成本可以忽略，换来的是「盘上那一块就是全部状态」——不做内存缓存，
每次操作都从盘上读，落盘失败就不会留下「内存变了盘上没变」的中间态。

坏文件的处理照 harness/meta.py：读不出来、结构不对，就换成 .bad-<时间戳> 留档
（不覆盖上一次的坏件），从空板起步，并在新板的流水里记一笔——账本是大家共同的
依据，带着错账跑比从空板重来更糟，但坏了这件事必须有人看得见。
"""
import json
import logging
import os
import threading
import time

import src.app_state as _st

from . import types as _T

log = logging.getLogger(__name__)

_LOCKS = {}
_LOCKS_GUARD = threading.Lock()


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


def board_path(root_sid):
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


def load(root_sid):
    """读板。文件不存在 = 空板（第一次写之前不落盘）。损坏的板隔离后返回空板，
    并在新板的流水里记一笔损坏。"""
    root_sid = str(root_sid)
    p = board_path(root_sid)
    try:
        with open(p, "r", encoding="utf-8-sig") as f:
            raw = f.read()
    except FileNotFoundError:
        return _T.new_board(root_sid)
    except OSError as e:
        raise _T.TeamError("任务板读不出来：%s" % e, "TEAM_STORE_IO")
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
        _quarantine(p, e)
        board = _T.new_board(root_sid)
        _note_corrupt(board, str(e))
        save(board)      # 「坏过一次」要落到盘上——不落盘的话这条记录只活在这一次返回值里
        return board
    return d


def _note_corrupt(board, why):
    board["seq"] += 1
    board["events"].append({"seq": board["seq"], "at": _T.now_ms(), "kind": "corrupt",
                            "actor": "system", "text": why[:_T.EVENT_TEXT_MAX]})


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
    落盘失败抛 TEAM_TASK_PERSISTENCE_UNCONFIRMED：fn 已经改过内存里那份临时
    对象，但盘上还是旧的——不缓存内存态，所以重试是安全的；照 DSH 的说法，
    重试前先读一次。"""
    root_sid = str(root_sid)
    with _lock_for(root_sid):
        board = load(root_sid)
        result = fn(board)
        if not save(board):
            raise _T.TeamError(
                "任务板的这次改动没有确认落盘（盘上可能还是旧的），重试前先读一次任务板",
                "TEAM_TASK_PERSISTENCE_UNCONFIRMED", {"root_sid": root_sid, "rev": board["rev"]})
        return result


def remove(root_sid):
    """删板（Lead 会话被删时连带）。文件不在也算成功。"""
    forget(root_sid)
    try:
        os.remove(board_path(root_sid))
        return True
    except FileNotFoundError:
        return False
    except OSError as e:
        log.warning("任务板删除失败：%s", e)
        return False


def all_roots():
    """盘上所有板的 Lead 会话 sid（清理孤儿板用：Lead 会话已经不在了）。"""
    d = board_dir()
    try:
        names = os.listdir(d)
    except OSError:
        return []
    out = []
    for n in names:
        if n.endswith(".json"):
            out.append(n[:-5])
    return out
