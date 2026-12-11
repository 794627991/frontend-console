# -*- coding: utf-8 -*-
"""负责人会话流里两张卡的持久记录：用户 @ 成员的那一行（team_direct）、成员答复的
回显那一行（team_reply）。

这两种事件只记在后端内存的账本里、不进 CLI 转写（CLI 没收到它们）：后端一重启、
或者账本被新事件挤出，内存里就没有了。用户要这两张卡一直在、重启也在（用户拍板
「这个红框内的回来的通知卡我很喜欢，务必保留」）。所以发出事件时往盘上追加一行；
主投影重建时（v4hub._hydrate_main）读回来、按时刻放回转写行之间。

文件在任务板目录下的 marks/ 里，一个负责人会话一个，只追加。一行一条 JSON：
{at, kind, text, …这一种卡自己的键}，键名与投影行一致。读的时候坏行跳过。
回滚会话（/rewind）不动它：被回滚掉的那几轮里出的卡照旧留着——这两张卡记的是
「发生过的事」，回滚收的是模型的上下文。
"""
import json
import logging
import os
import re
import threading
import time

from . import store as _S

log = logging.getLogger(__name__)

KINDS = ("team_direct", "team_reply")
FIELDS = {                       # 每种卡自己的键（与投影行、前端读的键同名）
    "team_direct": ("to", "results", "n_images", "files"),
    "team_reply": ("member", "msid"),
}
_LISTS = ("to", "results", "files")      # 值是列表的那几个键：缺了就是空列表，不是空串
MAX_ROWS = 5000                  # 读回时最多取最近这么多条（账本留 2000 条，这里留宽些）

_LOCK = threading.RLock()        # 追加写串行化
_RE_SID = re.compile(r"[0-9A-Za-z_-]{1,80}\Z")
_READ_TRIES = 4                  # 读撞上「刚写完、正被别的程序占着」时最多试这么多次
_READ_WAIT = 0.02
_sleep = time.sleep              # 测试替换这一个名字来快进等待
_open = open                     # 测试替换这一个名字来模拟「文件被占用」
_warned = set()


def now_ms():
    return int(time.time() * 1000)


def path(sid):
    """记录文件的路径。sid 来自请求与元数据，不像会话标识的给 None——不往路径上传。"""
    sid = str(sid if sid is not None else "")
    if not _RE_SID.match(sid):
        return None
    return os.path.join(_S.board_dir(), "marks", "%s.jsonl" % sid)


def _norm(kind, text, fields):
    """一行记录：每种卡只带自己的键，值收成能落成 JSON 的那几种。不抛——盘上的坏值
    顶多变成一个空键，不能让读的人失败。"""
    row = {"at": 0, "kind": kind, "text": str(text or "")}
    for k in FIELDS[kind]:
        v = fields.get(k)
        if k in _LISTS:
            row[k] = list(v) if isinstance(v, (list, tuple)) else []
        elif k == "n_images":
            try:
                row[k] = int(v or 0)
            except (TypeError, ValueError):
                row[k] = 0
        else:
            row[k] = "" if v is None else str(v)
    return row


def from_ledger(env):
    """账本里的一条事件 → 与盘上记录同形的一条；不是这两种事件、或没有时刻的给 None。"""
    t = env.get("type") if isinstance(env, dict) else None
    if t not in KINDS:
        return None
    row = _norm(t, env.get("text"), env)
    try:
        row["at"] = int(env.get("ts") or 0)
    except (TypeError, ValueError):
        row["at"] = 0
    return row if row["at"] > 0 else None


def key(row):
    """两条记录是不是同一张卡：哪一种、哪一刻、正文开头。只看前两样的话，同一毫秒出的
    两张同种卡（两个成员同时答复）会被当成一张。"""
    return (row.get("kind"), int(row.get("at") or 0), str(row.get("text") or "")[:80])


def record(sid, kind, payload, env=None):
    """发事件的同时记一行。payload 就是交给 emit 的那一份，env 是 emit 盖好章退回来的
    信封——取它上面的时刻（投影行用的也是它，回读时才放得回原位），拿不到就用现在。
    返回是否落盘。落不了盘只记日志：卡这次照样进会话流，只是重启后少这一张。"""
    p = path(sid)
    if p is None or kind not in KINDS or not isinstance(payload, dict):
        return False
    row = _norm(kind, payload.get("text"), payload)
    try:
        row["at"] = int((env.get("ts") if isinstance(env, dict) else 0) or 0)
    except (TypeError, ValueError):
        row["at"] = 0
    if not row["at"]:
        row["at"] = now_ms()
    try:
        line = json.dumps(row, ensure_ascii=False, default=str)
        with _LOCK:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with _open(p, "a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()
                os.fsync(f.fileno())
        return True
    except Exception as e:
        if sid not in _warned:
            _warned.add(sid)
            log.warning("会话 %s 的两张卡持久记录没能落盘（重启后会少这一张）：%s", sid, e)
        return False


def _read_text(p):
    """把文件读成字符串；不存在给空串。PermissionError 重试一小会儿（写方刚追加完、
    安全软件 / 索引正扫着它），理由同任务板的读。"""
    wait = _READ_WAIT
    for i in range(_READ_TRIES):
        try:
            with _open(p, "r", encoding="utf-8-sig", errors="replace") as f:
                return f.read()
        except FileNotFoundError:
            return ""
        except PermissionError:
            if i == _READ_TRIES - 1:
                raise
            _sleep(wait)
            wait = wait * 2


def load(sid):
    """读回这个会话的记录，按时刻升序（同一时刻按落盘先后）。文件不存在、读不出来
    给空表——读不出来的那一次重建少几张卡，文件还在，下次重建照常读。"""
    p = path(sid)
    if p is None:
        return []
    try:
        raw = _read_text(p)
    except (OSError, ValueError) as e:
        log.warning("会话 %s 的两张卡持久记录读不出来（这次重建少这几张）：%s", sid, e)
        return []
    rows = []
    for ln in [x for x in raw.split("\n") if x.strip()][-MAX_ROWS:]:
        ln = ln.strip()
        if not ln:
            continue
        try:
            r = json.loads(ln)
            if not isinstance(r, dict) or r.get("kind") not in KINDS:
                continue
            at = int(r.get("at") or 0)
            if at <= 0:
                continue
        except ValueError:
            continue                # 写到一半断电留下的半行：跳过
        row = _norm(r["kind"], r.get("text"), r)
        row["at"] = at
        rows.append(row)
    rows.sort(key=lambda r: r["at"])
    return rows


def drop(sid):
    """删会话时清掉它的记录。"""
    p = path(sid)
    if p is None:
        return
    try:
        with _LOCK:
            os.remove(p)
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning("会话 %s 的两张卡持久记录删不掉：%s", sid, e)
