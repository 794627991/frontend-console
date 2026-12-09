# -*- coding: utf-8 -*-
"""团队编队：岗位表的默认值、归一、启动选择的推导（纯数据，不做 IO）。

编队由用户在界面上配，全局一份；存取在 harness 域（claude_default），这里只认
传进来的值。一个岗位 = 岗位名（也是席位成员的成员名、@ 的写法）+ 原型 + 触发
方式 + 可选的方案 / 模型 + 可选的常设交代。

成员用哪个方案与模型，编队这一侧的推导顺序（launch_choice）：
  1 点名的岗位配了的；
  2 该原型在编队里第一个配了的岗位——只取方案与模型，不占席位。负责人多半只写
    原型不点名岗位，没有这一条，用户给审核配的模型就被绕过去了；
  3 编队没规定（返回空，由调用方按「负责人给的 model → 跟负责人」定）。
方案与模型此刻还用不用得了（方案被删、模型被移出表）不在这里判：那要读方案表。

另有两份规则也在这里（都是纯函数）：用户 @ 岗位的写法（parse_direct）与岗位自动接
任务的范围（due_posts）。范围由用户在编队里定——只有触发方式是「自动接」的岗位、任务
又显式标了原型才自动；其余任务照旧就绪也不开始（用户拍板「任务板是账本不是调度器」）。
"""
import re

from . import graph as _G
from . import types as _T
from .archetypes import ARCHETYPES, clean_archetype

POST_MAX = 16             # 岗位数上限
BRIEF_MAX = 2000          # 常设交代的字数上限
SCHEME_MAX = 60
MODEL_MAX = 80
POST_ID_MAX = 40

TRIGGERS = ("task", "named")
_TRIGGER_TITLE = {"task": "自动接任务", "named": "点名才动"}
_DEFAULT_TRIGGER = {"reviewer": "task", "designer": "task",
                    "explorer": "task", "worker": "named"}

_RE_POST_ID = re.compile(r"[A-Za-z0-9_-]{1,%d}\Z" % POST_ID_MAX)

DEFAULT_POSTS = (
    {"id": "reviewer", "name": "审核", "archetype": "reviewer", "trigger": "task",
     "scheme": "", "model": "", "brief": ""},
    {"id": "designer", "name": "设计", "archetype": "designer", "trigger": "task",
     "scheme": "", "model": "", "brief": ""},
    {"id": "worker", "name": "执行", "archetype": "worker", "trigger": "named",
     "scheme": "", "model": "", "brief": ""},
    {"id": "explorer", "name": "探查", "archetype": "explorer", "trigger": "task",
     "scheme": "", "model": "", "brief": ""},
)

_FIELDS = ("id", "name", "archetype", "trigger", "scheme", "model", "brief")


def default_roster():
    """内置的默认编队（每次给一份新的，调用方改坏了不影响这里）。"""
    return [dict(p) for p in DEFAULT_POSTS]


def trigger_title(trigger):
    return _TRIGGER_TITLE.get(trigger, trigger or "")


def clean_post_name(value, field="岗位名"):
    """岗位名：成员名的规则（保留名 lead / user 在那里拒），另加不许带 #——名字里带 #
    留给临时成员的自动取名（<原型>#<序号>）。"""
    s = _T.clean_name(value, field)
    if "#" in s:
        raise _T.TeamError("%s不能带 #（留给临时成员的自动取名）" % field,
                           "TEAM_INVALID_ARGUMENT")
    return s


def _optional(value, max_len, field):
    s = "" if value is None else str(value).strip()
    if len(s) > max_len:
        raise _T.TeamError("%s超长（%d 字符，上限 %d）" % (field, len(s), max_len),
                           "TEAM_ROSTER_INVALID")
    return s


def _clean_one(raw, index, taken_ids, taken_names):
    where = "第 %d 个岗位" % (index + 1)
    if not isinstance(raw, dict):
        raise _T.TeamError("%s不是对象" % where, "TEAM_ROSTER_INVALID")
    try:
        arch = clean_archetype(raw.get("archetype"))
    except ValueError as e:
        raise _T.TeamError("%s：%s" % (where, e), "TEAM_ROSTER_INVALID")
    if arch is None:
        raise _T.TeamError("%s没有原型" % where, "TEAM_ROSTER_INVALID")
    trigger = "" if raw.get("trigger") is None else str(raw.get("trigger")).strip()
    if not trigger:
        trigger = _DEFAULT_TRIGGER.get(arch, "named")
    elif trigger not in TRIGGERS:
        raise _T.TeamError("%s的触发方式不认识：%r（可选：%s）"
                           % (where, trigger, "、".join(TRIGGERS)), "TEAM_ROSTER_INVALID")
    out = {"id": "", "name": "", "archetype": arch, "trigger": trigger,
           "scheme": _optional(raw.get("scheme"), SCHEME_MAX, where + "的方案"),
           "model": _optional(raw.get("model"), MODEL_MAX, where + "的模型"),
           "brief": _optional(raw.get("brief"), BRIEF_MAX, where + "的常设交代")}
    if out["model"] and not out["scheme"]:
        raise _T.TeamError("%s给了模型却没给方案" % where, "TEAM_ROSTER_INVALID")
    try:
        out["name"] = clean_post_name(raw.get("name"))
    except _T.TeamError as e:
        raise _T.TeamError("%s：%s" % (where, e.message), "TEAM_ROSTER_INVALID")
    if out["name"].lower() in taken_names:
        raise _T.TeamError("%s的名字「%s」与别的岗位重名" % (where, out["name"]),
                           "TEAM_ROSTER_INVALID")
    pid = "" if raw.get("id") is None else str(raw.get("id")).strip()
    if pid:
        if not _RE_POST_ID.match(pid):
            raise _T.TeamError("%s的 id 不合法：%r（1~%d 个字符，字母、数字、下划线、连字符）"
                               % (where, pid, POST_ID_MAX), "TEAM_ROSTER_INVALID")
        if pid in taken_ids:
            raise _T.TeamError("%s的 id「%s」与别的岗位重复" % (where, pid),
                               "TEAM_ROSTER_INVALID")
    else:
        # 新岗位没带 id：按 post-<序号> 找第一个没被占的
        n = 1
        while "post-%d" % n in taken_ids:
            n += 1
        pid = "post-%d" % n
    out["id"] = pid
    taken_ids.add(pid)
    taken_names.add(out["name"].lower())
    return out


def clean_roster(value):
    """把一份编队归一成岗位列表。哪里不对都报 TEAM_ROSTER_INVALID，消息里指明第几个
    岗位。空编队合法（用户把岗位删光了，等于没有岗位）。"""
    posts = value.get("posts") if isinstance(value, dict) else value
    if not isinstance(posts, list):
        raise _T.TeamError("编队的 posts 不是列表", "TEAM_ROSTER_INVALID")
    if len(posts) > POST_MAX:
        raise _T.TeamError("岗位太多了（%d 个，上限 %d）" % (len(posts), POST_MAX),
                           "TEAM_ROSTER_INVALID")
    taken_ids, taken_names, out = set(), set(), []
    for i, raw in enumerate(posts):
        out.append(_clean_one(raw, i, taken_ids, taken_names))
    return out


def roster_from(value):
    """读出来就用的入口：没配过（None）给默认编队，配了但值不合用也给默认，都不抛——
    读路径不写盘，调用方不必各自兜一遍。用户删光了（posts 是空列表）就是空编队。"""
    if value is None:
        return default_roster()
    try:
        return clean_roster(value)
    except _T.TeamError:
        return default_roster()


def post_by_id(posts, post_id):
    pid = str(post_id or "").strip()
    if not pid:
        return None
    return next((p for p in posts if p["id"] == pid), None)


def post_by_name(posts, name):
    """按岗位名精确找（@ 的写法、reassign 的 owner 都是它）。"""
    nm = str(name or "").strip()
    if not nm:
        return None
    return next((p for p in posts if p["name"] == nm), None)


def reserved_names(posts):
    """岗位名集合：临时成员不许用（席位成员的成员名就是岗位名，被占了 @ 就落空）。"""
    return {p["name"] for p in posts}


def _configured(post):
    return bool(post["scheme"] or post["model"])


def launch_choice(posts, archetype, post_id=None):
    """编队这一侧的启动选择 → (方案名, 模型名, 来源, 命中的岗位)。
    来源 "post"：点名的岗位配了的；"archetype"：同原型岗位配了的；""：编队没规定
    （岗位为 None）。模型名留空表示用那个方案的默认模型。"""
    post = post_by_id(posts, post_id)
    if post is not None and _configured(post):
        return post["scheme"], post["model"], "post", post
    arch = archetype if archetype in ARCHETYPES else None
    if arch is not None:
        for p in posts:
            if p["archetype"] == arch and _configured(p):
                return p["scheme"], p["model"], "archetype", p
    return "", "", "", None


def lead_summary_text(posts):
    """给负责人看的编队摘要（系统提示词里的一段）：一行一个岗位。"""
    if not posts:
        return "（用户没有配岗位）"
    out = []
    for p in posts:
        out.append("- %s（%s）：%s / %s"
                   % (p["name"], ARCHETYPES[p["archetype"]]["title"],
                      (p["scheme"] + (" / " + p["model"] if p["model"] else ""))
                      if _configured(p) else "跟负责人",
                      trigger_title(p["trigger"])))
    return "\n".join(out)


def public_post(post, resolved=None):
    """给界面与接口的岗位视图：编队里的字段 + 此刻解析出来的方案 / 模型。"""
    out = {k: post[k] for k in _FIELDS}
    out["configured"] = _configured(post)
    if resolved:
        out["resolved"] = dict(resolved)
    return out


# ---- 用户 @ 岗位 ----

# @ 记号的名字到第一个不能出现在岗位名里的字符为止。岗位名能有的字符是成员名的字符集
# 去掉 #（types._RE_NAME、clean_post_name），所以空白、标点都算终止——「@审核，看一下」是
# 中文输入法的常态写法，名字要是读到空白为止，这一句会整句落空、悄悄发给负责人
_RE_TOKEN = re.compile(r"[\w-]+")
# 名字后面紧跟的这几种全角标点当分隔、不进正文。只收全角的：半角的 : , ; 在代码、正则里
# 到处都是（「::before」），替用户删掉就是改了它的话
_SEPARATORS = "，、；："


def parse_direct(text, posts):
    """用户在负责人输入框里打的「@岗位 正文」→ (去重后的岗位列表, 正文)。

    消息 trim 后以 @ 开头才算直达；逐个吃开头的 @名字 记号，名字到第一个不能出现在
    岗位名里的字符为止（空白、标点都算），必须与岗位名精确相符；紧跟在名字后面的全角
    逗号、顿号、分号、冒号当分隔，不进正文。第一个记号就不是岗位 → ([], 原文)，这条不是
    直达，照常发给负责人。后面的记号对不上 → 从它开始全是正文，不报错（正文里本来就
    可能有 @）。同一个岗位出现两次只算一次。规则只有这一份，发送时以这里为准：前端为了
    在输入框里标出会被送达的记号，照这段又写了一份（teamdirect.parseDirect），两份由
    tests/test_team_direct_parity.py 拿同一批句子对拍。"""
    s = str(text or "").strip()
    if not s.startswith("@") or not isinstance(posts, (list, tuple)):
        return [], s
    targets, seen = [], set()
    body_at = len(s)            # 只有记号、没有正文
    at = 0                      # 当前这个记号的 @ 在哪
    while True:
        m = _RE_TOKEN.match(s, at + 1)     # @ 后面紧跟的不是名字字符时是 None
        post = post_by_name(posts, m.group() if m else "")
        if post is None:
            body_at = at        # 从这个对不上的记号开始全是正文
            break
        if post["id"] not in seen:
            seen.add(post["id"])
            targets.append(post)
        k = m.end()             # 跳过记号之间的空白与分隔标点
        while k < len(s) and (s[k].isspace() or s[k] in _SEPARATORS):
            k += 1
        if k >= len(s):
            break
        if s[k] != "@":
            body_at = k
            break
        at = k
    if not targets:
        return [], s
    return targets, s[body_at:]           # s 整句已去过首尾空白，body_at 又落在非空白上


# ---- 自动接 ----

def _seat_of(board, post_id):
    """占着某个岗位的成员登记；没人占返回 None。"""
    return next((m for m in board["members"] if m.get("post") == post_id), None)


def _held_back(board):
    """被放回之后没人再动过的任务：不自动接。放回有三种——成员做不了放回（release）、
    负责人重新打开（reopen）、负责人取消指派（流水里也是 reassign，但任务回到了没人持有）。

    成员做不了把任务放回去，岗位转头又把它接走，它再做不了、再放回——成了一个自己
    转圈的循环，每圈都花一轮模型。负责人取消指派是明摆着不想让这个岗位做它（多半是要
    派给别人），接回去等于取消不了。要让它重新自动接，得有人动它一下：指派、改依赖、
    改说明都会在流水里留下新的一条。"""
    last = {}
    for e in board["events"]:
        if e.get("task"):
            last[e["task"]] = e["kind"]
    held = {tid for tid, kind in last.items() if kind in ("release", "reopen")}
    held |= {t["id"] for t in board["tasks"]
             if last.get(t["id"]) == "reassign" and t.get("owner") is None}
    return held


def due_posts(board, posts, is_busy):
    """板上哪些任务该由哪个岗位自动接 → [(岗位, 任务)]，按板上的任务顺序。

    一个任务该被自动接，要同时满足四条：待处理、依赖全部完成、没有人持有、标了原型；
    并且编队里有原型相同、触发方式是「自动接」的岗位；被放回 / 重新打开 / 取消指派之后
    没人再动过的不算（_held_back）。挑岗位按编队顺序：先挑手上没有活的、这一轮还没接活、
    而且当前不忙的；只剩在忙的就给它（消息排进它的收件箱）。一个岗位手上同时只有一件：
    它的席位成员名下还有进行中的任务就不再接，排着的任务等它做完，下一次改板时再接——
    一口气把几件都压给它，它自己排不出先后。同原型配两个岗位就能两个一起接。
    is_busy(成员名) 由调用方给（看会话对象是调用方的事）。"""
    holding = {t.get("owner") for t in board["tasks"] if t.get("status") == "in_progress"}

    def idle(post):
        m = _seat_of(board, post["id"])
        return m is None or (m["name"] not in holding and not is_busy(m["name"]))

    def free(post):
        m = _seat_of(board, post["id"])
        return m is None or m["name"] not in holding

    out, taken = [], set()
    held = _held_back(board)
    tasks = board["tasks"]
    for task in tasks:
        if task.get("status") != "pending" or task.get("owner") is not None:
            continue
        arch = task.get("archetype")
        if (not arch or task["id"] in held
                or not _G.task_ready(tasks, task)):
            continue
        able = [p for p in posts
                if p["archetype"] == arch and p["trigger"] == "task"
                and p["id"] not in taken and free(p)]
        if not able:
            continue
        pick = next((p for p in able if idle(p)), able[0])
        out.append((pick, task))
        taken.add(pick["id"])
    return out
