# -*- coding: utf-8 -*-
"""Agent Teams 任务板：数据类型、输入归一与错误码（纯数据，不做 IO）。

任务是完整的版本化快照：每次改动 revision 严格 +1，改的人带上次读到的
revision（expected_revision）做比较并交换——两个成员同时改同一个任务，后到的
报 TEAM_TASK_STALE_REVISION 重读，不会静默覆盖先到的。

与 DSH 的 TeamTaskSnapshot 的字段差异（每一样都有用途）：
- ownerId / ownerName 合并成 owner（成员名）：成员是独立会话，名字在成员表里唯一；
  模型只认名字，会话 sid 对模型没有意义；
- archetype：建议用哪个原型做（审核任务靠它识别）；
- result：完成结论——审核类任务首行写 PASS / FAIL；
- reports：成员的阶段性汇报（team_wait 靠它唤醒 Lead）；
- created_at / started_at / completed_at：面板显示时长、排查谁卡住了。

板上的 events 是操作流水：谁、什么时候、对哪个任务做了什么。它同时是
team_wait 的唤醒依据（事件带递增的 seq）。成员身份在传输层是可靠的（成员会话的
MCP server 携带它自己的会话 sid），但账本出了错要能查，所以流水留着。
"""
import re
import time

BOARD_VERSION = 1

STATUSES = ("pending", "in_progress", "completed", "deleted")
ACTIONS = ("claim", "release", "edit", "set_dependencies", "complete",
           "reopen", "reassign", "delete")
LEAD_ONLY_ACTIONS = ("reassign",)

MAX_TASKS = 256            # 未删除任务的上限（照 DSH；删掉的不占名额）
EVENTS_MAX = 200           # 操作流水上限（环形，只留最近的）
REPORTS_MAX = 20           # 单个任务留多少条汇报
SUBJECT_MAX = 200
DESCRIPTION_MAX = 16384
RESULT_MAX = 4000          # 完成结论超长截断，不拒——成员的结论不该因为长被丢
REPORT_MAX = 2000
EVENT_TEXT_MAX = 300
NAME_MAX = 40
MAX_MEMBERS = 32           # 成员登记表硬上限（活跃成员的上限在拉起成员的地方判）

LEAD = "lead"              # Lead 自己认领时 owner 的保留名；成员不许叫这个名字
USER = "user"              # 板上「用户直达」事件的 actor；同样不许当成员名
RESERVED_NAMES = (LEAD, USER)

_RE_TASK_ID = re.compile(r"^task-([1-9][0-9]*)$")
_RE_NAME = re.compile(r"^[\w#-]{1,%d}$" % NAME_MAX)


def now_ms():
    return int(time.time() * 1000)


class TeamError(Exception):
    """任务板错误。code 是稳定的错误码（模型与测试按它判），message 给人看，
    data 带可选的补充（如 CAS 失败时的当前 revision）。"""

    def __init__(self, message, code, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = dict(data or {})

    def to_dict(self):
        d = {"ok": False, "code": self.code, "err": self.message}
        if self.data:
            d["data"] = self.data
        return d


def new_board(root_sid):
    return {"version": BOARD_VERSION, "root_sid": str(root_sid),
            "next_task_number": 1, "rev": 0, "seq": 0,
            "tasks": [], "members": [], "events": []}


def new_task(tid, subject, description, blocked_by, write_scopes, archetype, now=None):
    """新任务一律 pending、无负责人、revision 为 1。字段已经过 clean_* 归一。"""
    return {"id": tid, "revision": 1, "subject": subject, "description": description,
            "status": "pending", "owner": None, "blocked_by": list(blocked_by),
            "write_scopes": list(write_scopes), "archetype": archetype,
            "result": "", "reports": [],
            "created_at": now_ms() if now is None else int(now),
            "started_at": 0, "completed_at": 0}


def new_member(name, sid, archetype, now=None, post=None):
    """成员登记。post 是它占的岗位 id（编队里的岗位，成员名就是岗位名）；临时成员
    不带这个键——旧板读回来也都没有，用 .get("post") 认席位。"""
    m = {"name": name, "sid": str(sid), "archetype": archetype or None,
         "created_at": now_ms() if now is None else int(now)}
    if post:
        m["post"] = str(post)
    return m


# ---- 输入归一（照 DSH validation.ts：必填文本 trim 后非空且不超长）----

def clean_text(value, field, max_len):
    s = "" if value is None else str(value).strip()
    if not s:
        raise TeamError("%s 不能为空" % field, "TEAM_INVALID_ARGUMENT")
    if len(s) > max_len:
        raise TeamError("%s 超长（%d 字符，上限 %d）" % (field, len(s), max_len),
                        "TEAM_INVALID_ARGUMENT")
    return s


def clip_text(value, max_len):
    """可长可短的文本：超了截断，不拒。"""
    s = "" if value is None else str(value).strip()
    return s if len(s) <= max_len else s[:max_len]


def clean_scope(value):
    """写范围：工作目录下的相对路径（文件或目录前缀），统一成正斜杠、无首尾斜杠。
    绝对路径、上跳、空项都不收——它只是提示，但要是连路径都不是就提示不了任何东西。"""
    raw = "" if value is None else str(value).strip()
    s = raw.replace("\\", "/")
    if not s or s.startswith("/") or re.match(r"^[A-Za-z]:", s) or s.startswith("~"):
        raise TeamError("write_scopes 必须是工作目录下的相对路径：%r" % raw,
                        "TEAM_INVALID_WRITE_SCOPE")
    parts = [p for p in s.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise TeamError("write_scopes 必须是工作目录下的相对路径：%r" % raw,
                        "TEAM_INVALID_WRITE_SCOPE")
    return "/".join(parts)


def clean_scopes(values):
    """写范围列表：归一 + 去重（保持先后）。不是列表就报参数错。"""
    if values is None:
        return []
    if isinstance(values, (str, bytes)) or not hasattr(values, "__iter__"):
        raise TeamError("write_scopes 必须是路径列表", "TEAM_INVALID_ARGUMENT")
    out = []
    for v in values:
        s = clean_scope(v)
        if s not in out:
            out.append(s)
    return out


def clean_name(value, field="成员名"):
    s = "" if value is None else str(value).strip()
    if not _RE_NAME.match(s):
        raise TeamError("%s不合法：%r（1~%d 个字符，字母、数字、下划线、连字符、#、中文）"
                        % (field, s, NAME_MAX), "TEAM_INVALID_ARGUMENT")
    if s.lower() in RESERVED_NAMES:
        raise TeamError("%s不能用保留名 %s" % (field, s.lower()), "TEAM_INVALID_ARGUMENT")
    return s


def task_number(task_id):
    """task-N 的 N；不是这个形状返回 None。不替调用方修剪空白：板上存的 id 必须
    是规范的，带空白的按损坏处理。"""
    if not isinstance(task_id, str):
        return None
    m = _RE_TASK_ID.match(task_id)
    return int(m.group(1)) if m else None


# ---- 读回校验 ----

def validate_board(d):
    """读回时校验整块板的结构。返回问题清单（空 = 合法）。

    任何一条不满足都按损坏处理（见 store.load）：账本是 Lead 与成员共同的依据，
    宁可隔离坏文件、从空板重来，也不能带着错账继续跑。依赖图的存在性与成环
    校验在 graph.assert_graph，这里只看单条记录的形状与全板的编号、顺序。"""
    bad = []
    if not isinstance(d, dict):
        return ["不是 JSON 对象"]
    if d.get("version") != BOARD_VERSION:
        bad.append("version 不是 %r" % BOARD_VERSION)
    if not isinstance(d.get("root_sid"), str) or not d["root_sid"]:
        bad.append("root_sid 缺失")
    for key in ("next_task_number", "rev", "seq"):
        v = d.get(key)
        if not isinstance(v, int) or isinstance(v, bool) or v < (1 if key == "next_task_number" else 0):
            bad.append("%s 不是合法的整数" % key)
    for key in ("tasks", "members", "events"):
        if not isinstance(d.get(key), list):
            bad.append("%s 不是列表" % key)
            return bad

    seen_ids, seen_names, seen_sids, max_no = set(), set(), set(), 0
    for t in d["tasks"]:
        where = "任务 %s" % (t.get("id") if isinstance(t, dict) else "?")
        if not isinstance(t, dict):
            bad.append(where + "不是对象")
            continue
        no = task_number(t.get("id"))
        if no is None:
            bad.append(where + "的 id 形状不对")
            continue
        if t["id"] in seen_ids:
            bad.append(where + "的 id 重复")
        seen_ids.add(t["id"])
        max_no = max(max_no, no)
        rev = t.get("revision")
        if not isinstance(rev, int) or isinstance(rev, bool) or rev < 1:
            bad.append(where + "的 revision 不合法")
        if t.get("status") not in STATUSES:
            bad.append(where + "的 status 不合法")
        for key in ("subject", "description", "result"):
            if not isinstance(t.get(key), str):
                bad.append(where + "的 %s 不是字符串" % key)
        owner = t.get("owner")
        if owner is not None and not isinstance(owner, str):
            bad.append(where + "的 owner 不合法")
        for key in ("blocked_by", "write_scopes"):
            v = t.get(key)
            if not isinstance(v, list) or any(not isinstance(x, str) for x in v):
                bad.append(where + "的 %s 不是字符串列表" % key)
        arch = t.get("archetype")
        if arch is not None and not isinstance(arch, str):
            bad.append(where + "的 archetype 不合法")
        for key in ("created_at", "started_at", "completed_at"):
            v = t.get(key)
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                bad.append(where + "的 %s 不合法" % key)
        reps = t.get("reports")
        if not isinstance(reps, list) or any(
                not isinstance(r, dict) or not isinstance(r.get("text"), str) for r in reps):
            bad.append(where + "的 reports 不合法")
    if isinstance(d.get("next_task_number"), int) and d["next_task_number"] <= max_no:
        bad.append("next_task_number 没有越过已有任务的最大编号")

    for m in d["members"]:
        where = "成员 %s" % (m.get("name") if isinstance(m, dict) else "?")
        if not isinstance(m, dict) or not all(isinstance(m.get(k), str) and m[k]
                                              for k in ("name", "sid")):
            bad.append(where + "缺名字或会话 sid")
            continue
        if m["name"] in seen_names:
            bad.append(where + "的名字重复")
        if m["sid"] in seen_sids:
            bad.append(where + "的会话 sid 重复")
        seen_names.add(m["name"])
        seen_sids.add(m["sid"])
        post = m.get("post")
        if post is not None and (not isinstance(post, str) or not post):
            bad.append(where + "的岗位标记不合法")

    last = 0
    for e in d["events"]:
        if not isinstance(e, dict) or not isinstance(e.get("seq"), int):
            bad.append("流水里有一条不成形")
            break
        if e["seq"] <= last:
            bad.append("流水的 seq 不是递增的")
            break
        last = e["seq"]
    return bad
