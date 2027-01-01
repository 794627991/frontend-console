# -*- coding: utf-8 -*-
"""v4 投影协议纯函数：行模型 + delta 封闭五操作 + apply + coalesce。

对照 ZCode packages/shared/src/zcode-protocol-v4/{rows,delta,apply,coalesce}.ts：

- 操作集封闭：row.appended / row.upserted / row.removed / row.delta /
  state.updated。没有中间插入、没有移动、没有字段级 patch——模型表达不了
  的结构变化一律由服务端发 snapshot resync，客户端没有猜结构的代码路径。
- 行规则：row 自包含（渲染任一行不需看别的行）；结构变化换整行
  （upserted）；文本增长只 append（row.delta）；turnId 是行上的标签不是容器。
- apply 与 coalesce 语义保持：apply(s, coalesce(ds)) 与 apply(s, ds) 逐字节
  一致（tests/v4_golden/golden.json 黄金夹具，Python 端与 JS 端
  web/js/harness/v4proto.js 双端必须同时跑绿——双端共享代码的替身）。

纯函数无 IO 无锁；snapshot 为可变 dict，apply 就地修改并返回同一引用
（服务端投影与前端 store 各自持有，互不共享实例）。
"""
import re

ROW_KINDS = (
    "turn_header",     # 回合头（组）：state=running|success|error|cancelled
    "user_input",      # 用户消息行（文本/files/images 路径数组）
    "assistant_text",  # 助手正文行（可流式 append text）
    "reasoning",       # 思考行（可流式 append text，默认折叠滚播）
    "tool_call",       # 工具行：status 流转，终态带 output/endedAt/dur
    "subagent",        # 子代理行（主窗口唯一形态：无正文，childTopic 供下钻）
    "steer_input",     # 回合中的插话：state=queued|drained|dropped，steerId 对账、原地翻状态
    "marker",          # 杂项分隔行：renew/sysnote/audit/exit/model_switch/interrupted
)

TOOL_STATUS = (
    "streaming_input", "running", "success", "error", "cancelled",
)

# row.delta 允许的流式路径（行内字符串追加；越界 no-op）
STREAM_PATHS = ("text", "inputText", "summary")


def _deepcopy_json(v):
    """JSON 语义深拷贝（不引入 copy 依赖；只处理 dict/list/标量）。"""
    if isinstance(v, dict):
        return {k: _deepcopy_json(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_deepcopy_json(x) for x in v]
    return v


def new_snapshot(epoch=""):
    """空快照。state 为 A 区（键级浅合并），rows 为全量行（服务端持有；
    出 wire 时才截尾窗）。"""
    return {"seq": 0, "epoch": epoch, "state": {}, "rows": [], "total": 0}


def mk_row(row_id, turn_id, kind, at, at_seq, **fields):
    row = {"rowId": row_id, "turnId": turn_id, "kind": kind,
           "at": at, "atSeq": at_seq}
    row.update(fields)
    return row


def d_row_appended(row):
    return {"op": "row.appended", "row": row}


def d_row_upserted(row):
    return {"op": "row.upserted", "row": row}


def d_row_removed(from_row_id):
    """后缀截断：删除 rowId >= from_row_id 的全部行（rewind 用）。"""
    return {"op": "row.removed", "fromRowId": from_row_id}


def d_row_delta(row_id, path, append):
    return {"op": "row.delta", "rowId": row_id, "path": path, "append": append}


def d_state(patch):
    return {"op": "state.updated", "patch": patch}


# ---------------------------------------------------------------------------
# apply（协议规范实现；服务端投影推进与前端 store 共用同一语义）
# ---------------------------------------------------------------------------

class Index(object):
    """投影的加速结构：行号 → 在 rows 里的下标，加用户回合头的行号序列。

    语义上不存在——不带它推进投影，逐行结果相同，只是每找一个行号都要把全部行扫一遍；行数上万时
    每条事件要找好几次，重放一个这样的会话光找行就是几秒。只认投影自己的三种变化（末尾追加、
    原位换行、砍后缀）。别处直接改了 rows 而行数变了（清空、增删、整个替换），下一次找行会整个
    重建；只改某一行的行号、行数不变的改法认不出来——行只能经推进产生，别那么改。"""

    __slots__ = ("at", "heads")

    def __init__(self):
        self.at = {}            # 行号 → 下标
        self.heads = None       # 用户回合头的行号，按行序；None = 要重算


def _resync(index, rows):
    """索引按当前的行整个重建。同一个行号出现多次时先来的那一行说了算，与线性找一致。"""
    index.at.clear()
    for i, r in enumerate(rows):
        index.at.setdefault(r["rowId"], i)
    index.heads = None


def row_at(snap, rid, index=None):
    """行号在 rows 里的下标，没有返回 -1。"""
    rows = snap["rows"]
    if index is None:
        for i, r in enumerate(rows):
            if r["rowId"] == rid:
                return i
        return -1
    at = index.at
    if len(at) != len(rows):
        _resync(index, rows)
    i = at.get(rid, -1)
    if i >= 0:
        return i if rows[i]["rowId"] == rid else _scan(rows, rid)
    if len(at) == len(rows):
        return -1                    # 索引是全的：没登记就是没有这一行
    return _scan(rows, rid)          # 行号有重复、索引记不全：只能扫


def _scan(rows, rid):
    for i, r in enumerate(rows):
        if r["rowId"] == rid:
            return i
    return -1


def _arrived(index, rows, rid):
    """一行进了投影的末尾：记进索引。"""
    index.at[rid] = len(rows) - 1
    if index.heads is not None and _user_turn(rows[-1]):
        index.heads = None


def _apply_appended(snap, row, index=None):
    rid = row["rowId"]
    rows = snap["rows"]
    if row_at(snap, rid, index) >= 0:
        return snap                         # 已存在：幂等 no-op
    rows.append(dict(row))                  # 拷贝入账：不与 delta 输入共享引用
    snap["total"] += 1
    if index is not None:
        _arrived(index, rows, rid)
    return snap


def _apply_upserted(snap, row, index=None):
    rid = row["rowId"]
    rows = snap["rows"]
    i = row_at(snap, rid, index)
    if i >= 0:
        if (index is not None and index.heads is not None
                and _user_turn(rows[i]) != _user_turn(row)):
            index.heads = None              # 换得它成了回合头、或不再是：回合头序列要重算
        rows[i] = dict(row)                 # 换整行（结构变化）
        return snap
    rows.append(dict(row))                  # 未加载/新增：等价 appended
    snap["total"] += 1
    if index is not None:
        _arrived(index, rows, rid)
    return snap


def _apply_removed(snap, from_row_id, index=None):
    # rowId 混型（int / str）时 `<` 直接 TypeError。
    # 统一按「数值优先、否则字符串序」比较——同型时行为与旧实现完全一致。
    def _lt(a, b):
        try:
            return a < b
        except TypeError:
            return str(a) < str(b)
    keep = [r for r in snap["rows"] if _lt(r["rowId"], from_row_id)]
    removed = len(snap["rows"]) - len(keep)
    snap["rows"][:] = keep
    snap["total"] = max(0, snap["total"] - removed)
    if index is not None and removed:
        _resync(index, snap["rows"])        # 留下的行往前挪了，下标整个重排（砍行是回退才用的，低频）
    return snap


def _apply_row_delta(snap, row_id, path, append, index=None):
    if path not in STREAM_PATHS or not append:
        return snap
    i = row_at(snap, row_id, index)
    if i >= 0:
        r = snap["rows"][i]
        was = index is None or index.heads is None or _user_turn(r)
        r[path] = (r.get(path) or "") + append
        if not was and _user_turn(r):
            index.heads = None              # 没有字的用户行被补上了字，成了回合头
    return snap                             # 窗口外/未加载：no-op 不猜


def _apply_state(snap, patch):
    snap["state"].update(patch)             # 键级整体替换，绝不深合并
    return snap


def apply_delta(snap, d, index=None):
    op = d.get("op")
    if op == "row.appended":
        return _apply_appended(snap, d["row"], index)
    if op == "row.upserted":
        return _apply_upserted(snap, d["row"], index)
    if op == "row.removed":
        return _apply_removed(snap, d["fromRowId"], index)
    if op == "row.delta":
        return _apply_row_delta(snap, d["rowId"], d["path"], d["append"], index)
    if op == "state.updated":
        return _apply_state(snap, d["patch"])
    return snap                             # 未知 op：no-op（协议封闭集外不猜）


def apply_deltas(snap, deltas, index=None):
    for d in deltas:
        apply_delta(snap, d, index)
    return snap


# ---------------------------------------------------------------------------
# coalesce（帧内 delta 合并；语义保持：apply(s, coalesce(ds)) ≡ apply(s, ds)）
# ---------------------------------------------------------------------------

def coalesce(deltas):
    out = []
    for d in deltas:
        op = d.get("op")
        if op == "row.delta":
            prev = out[-1] if out else None
            if (prev is not None and prev.get("op") == "row.delta"
                    and prev["rowId"] == d["rowId"] and prev["path"] == d["path"]):
                prev["append"] += d["append"]          # 相邻同 (rowId,path) 拼接
            else:
                out.append(dict(d))
        elif op == "state.updated":
            prev = out[-1] if out else None
            if prev is not None and prev.get("op") == "state.updated":
                prev["patch"].update(d["patch"])       # 相邻浅合并
            else:
                out.append({"op": "state.updated", "patch": dict(d["patch"])})
        elif op == "row.upserted":
            # 换整行吞掉更早的同 rowId 流式 delta（整行已含最新文本）
            rid = d["row"]["rowId"]
            out[:] = [x for x in out
                      if not (x.get("op") == "row.delta" and x["rowId"] == rid)]
            out.append(dict(d))
        elif op == "row.removed":
            # 后缀截断吞掉被截行的一切在途操作（屏障）
            frid = d["fromRowId"]
            out[:] = [x for x in out if not (
                (x.get("op") in ("row.delta",)
                 and x["rowId"] >= frid)
                or (x.get("op") in ("row.appended", "row.upserted")
                    and x["row"]["rowId"] >= frid))]
            out.append(dict(d))
        else:
            out.append(dict(d))
    return out


def _user_turn(row):
    """一行是不是一个用户回合的头：有字的用户消息。按回合数裁窗时按它数回合。"""
    return row.get("kind") == "user_input" and bool(str(row.get("text") or "").strip())


def wire_start_row(rows, tail_turns=0):
    """按回合数裁窗时窗口从哪一行开始：保最后 tail_turns + 1 个用户回合，从最上面那个回合的用户消息行起
    （多带的一个是「前面还有 N 轮」的锚）。返回那一行的行号，不裁返回 0。"""
    if not tail_turns or len(rows) <= 1:
        return 0
    cnt = 0
    for i in range(len(rows) - 1, -1, -1):
        if _user_turn(rows[i]):
            cnt += 1
            if cnt > tail_turns:
                return rows[i]["rowId"]
    return 0


def wire_first(rows, tail_turns=0, index=None):
    """同 wire_start_row。给了索引就不扫行：回合头序列由索引记着，只有它变了才重算一遍。"""
    if index is None:
        return wire_start_row(rows, tail_turns)
    if len(index.at) != len(rows):
        _resync(index, rows)
    if index.heads is None:
        index.heads = [r["rowId"] for r in rows if _user_turn(r)]
    heads = index.heads
    if tail_turns and len(heads) > tail_turns:
        return heads[len(heads) - tail_turns - 1]
    return 0


OLDER_PAGE_ROWS = 60                      # 往上翻时一页默认多少行
OLDER_MAX_ROWS = 200                      # 一页最多给多少行：前端要的行数夹在这个以内


def older_rows(rows, before, limit=0):
    """某一行之前更早的一页：行号小于 before 的行里，从末尾往前取 limit 行（limit 为 0 是全给）。
    返回 (这一页的行, 这页之前还有没有行)。页只按行数取、不看回合——首屏从一个回合的中间截断也没关系，
    前端看见这个回合在它手里没有头，会再取一页（用户拍板「全按照zcode来，只读模式可以退役」）。"""
    hi, n = 0, len(rows)
    while hi < n and rows[hi]["rowId"] < before:
        hi += 1
    lo = hi - limit if limit and hi > limit else 0
    return rows[lo:hi], lo > 0


# 上下文压缩后客户端注入的续接总结的开头。一个回合号底下只有回合头和这一条消息的，不是一个回合：转写回放把它
# 折成分割线、前端的展示模型把它并进前面的回合，这里的回合清单也不列它。
CONTINUED_SUMMARY = re.compile(r"^This session is being continued from a previous conversation", re.I)
TURN_PREVIEW = 160                        # 回合清单里每条提问留多少字（导轨悬停预览用）


def turn_preview(text):
    """一条提问的预览：压成一行，太长截到 TURN_PREVIEW 字加省略号。前端给新到的提问补刻度时截法相同。"""
    t = " ".join(str(text or "").split())
    return t if len(t) <= TURN_PREVIEW else t[:TURN_PREVIEW] + "…"


def turn_index(rows):
    """全量投影里有提问的回合，按行序——导轨画刻度用。前端手里只有尾部一窗，窗口之外的回合只能由服务端给；
    导轨不能把全量行都拉进展示模型（全量在手里时，会话进行中每来一条增量都要过一遍全部的行）。
    每项：t 回合号、f 这一回合的第一行、u 开口那条提问的行号、x 它的开头（只有附件没有字的提问留空）。
    与前端的展示模型同一规则，规则本身写在 TurnLedger 里。"""
    return TurnLedger().feed(rows).items()


class TurnLedger(object):
    """回合刻度的账，规则与分批喂法都在这里：同一个回合号的行算一个回合，中间隔着别的回合也是；没有回合号的
    行不另起回合；一个回合里的第二条提问（进行中续话）不另列；一个回合号底下只有一条续接总结的不算回合。
    按行号升序喂，喂一批记一批，随时能出此刻的刻度——主投影分层之后全量行不在一个地方（冻结区、热区、
    游离行各一摊），刻度不能对每一摊各算一遍再拼：被隔开又回来的回合会在回来那一段再算出一枚，按批也判不出
    「底下只有一条续接总结」。每回合记五样：第一行、非回合头的行数、第一条非头行是不是续接总结、
    开口那条提问的行号、它的开头。"""
    __slots__ = ("m",)

    def __init__(self, state=None):
        self.m = {t: list(v) for t, v in (state or {}).items()}

    def feed(self, rows):
        m = self.m
        for r in rows:
            tid = r.get("turnId") or ""
            if not tid:
                continue
            if r.get("kind") == "turn_header":
                if tid not in m:
                    m[tid] = [r["rowId"], 0, False, 0, ""]
                continue
            e = m.get(tid)
            if e is None:
                e = m[tid] = [r["rowId"], 0, False, 0, ""]
            e[1] += 1
            if e[1] == 1:
                e[2] = r.get("kind") == "user_input" and bool(
                    CONTINUED_SUMMARY.match(str(r.get("text") or "").strip()))
            if not e[3] and r.get("kind") == "user_input":
                e[3] = r["rowId"]
                e[4] = turn_preview(r.get("text"))
        return self

    def items(self):
        # 按第一行的行号排：账是按喂的先后记的，游离的回合头排在账的末尾、行号却靠前
        return [{"t": t, "f": e[0], "u": e[3], "x": e[4]}
                for t, e in sorted(self.m.items(), key=lambda kv: kv[1][0]) if e[3] and not (e[1] == 1 and e[2])]

    def dump(self):
        return {t: list(e) for t, e in self.m.items()}


def head_rows(rows):
    """一批行里的回合头：回合号 → 行号，头一次见到的说了算（与投影记回合头的写法一样：同一个回合号
    第二次起跑不另建头）。"""
    out = {}
    for r in rows:
        if r.get("kind") == "turn_header" and r.get("turnId"):
            out.setdefault(r["turnId"], r["rowId"])
    return out


def wire_snapshot(snap, tail=0, tail_turns=0, since_row=None, last_rows=0, meta=None):
    """出线快照：A 区 + rows（fromSeq 固定 0，客户端整体替换）+ turns（全量投影里有提问的回合，见 turn_index）。
    turnsTotal=全量 user 轮数（rows 被尾窗裁掉的历史轮数只能由服务端数，
    前端归档条「前 N 轮已归档」的真源——a24 实测尾窗重放数出「前 1 轮」）。

    meta：全量统计（first_row 全量首行、first_at 首行时刻、win_row 热区首行、turns 刻度、turns_total 轮数）。
    不给就从 snap["rows"] 推——前提是内存里是全量行；主投影分了层（更早的行在冻结区）时由调用方给。

    tail_turns（a41）：按回合数裁窗——用户实测重启后「会话变短/导轨数量
    不对/归档条没了」三现象同源：行数窗装不下 V3 形态的 20 回合窗（43 轮
    会话 385 行只剩 13 轮），回合被拦腰截断、窗内 <20 轮时前端
    _hgHistWinStart 算出 start=0 → 归档条自插判据（start>0）不触发。裁窗
    保最后 N 个完整回合（N+1 个 user 行为起点，多带 1 轮让前端窗口计算
    产生 start>0=归档条恢复）。
    tail（a41c）：默认 0=不启用。行数闸与回合闸并存必打架——a41c 实锤
    调用点删了 TAIL_ROWS 但本函数默认 tail=400 仍二次裁剪（22 轮≈410 行
    恰卡 400 被裁回 13 轮，「重启没修好」二连）。回合窗是唯一裁剪；tail
    仅剩单测直传用途。

    last_rows / since_row：新画法的主窗订阅按范围要（用户拍板「特别大的会话，先加载一部分，然后后续是
    自动加载的」）。带 last_rows 的只出全量行的最后一窗、不看回合窗；带 since_row 的从那一行出到末尾——
    前端说它已经有从这一行起的内容，它有的范围不变，快照落下来时已有的画面原样不动。两个都不带的
    照旧出整个回合窗。older 说这一份之前还有没有行，前端据此决定还能不能往上翻。"""
    rows = snap["rows"]
    first = meta["first_row"] if meta else (rows[0]["rowId"] if rows else 0)   # 全量首行
    if last_rows:
        if len(rows) > last_rows:
            rows = rows[-last_rows:]
    elif since_row is not None:
        rows = [r for r in rows if r["rowId"] >= since_row]
    else:
        # 分了层的主投影：窗口起点由调用方的 meta.win_row 给（在热区上算的提问行，与在全量行上算的一样）；
        # 窗口第一个回合的头留在热区里不出线，翻页时取得到
        start = meta["win_row"] if meta else wire_start_row(rows, tail_turns)
        if start:
            rows = [r for r in rows if r["rowId"] >= start]
        if tail and len(rows) > tail:
            rows = rows[-tail:]
    return {
        "seq": snap["seq"], "epoch": snap["epoch"],
        # state 必须深拷贝——浅拷贝 ({}, []) 里的嵌套对象
        # 与 delta 共享引用，前端 apply 一次就把服务端快照改脏（实测
        # {'a': 99} 回写）。
        "state": _deepcopy_json(snap["state"]),
        # rows 同样深拷（row 内 input 等嵌套对象与 delta 共享引用）
        "rows": [_deepcopy_json(r) for r in rows],
        "total": snap["total"],
        "firstRowId": rows[0]["rowId"] if rows else 0,
        # 全量首行时刻（裁剪前，用户实测「打开子代理卡顿」）——
        # 子 topic 行数尾窗裁掉首行后，前端轮时长基（_firstAt）会按尾窗
        # 首行算短（大子会话「已工作 X」缩水）；携全量首行时刻保真
        "firstAt": meta["first_at"] if meta else (snap["rows"][0].get("at", 0) if snap["rows"] else 0),
        "turnsTotal": meta["turns_total"] if meta else sum(1 for r in snap["rows"] if _user_turn(r)),
        "older": bool(rows) and rows[0]["rowId"] > first,
        # 全量投影的，不随 rows 的裁剪变：导轨要画全部回合
        "turns": meta["turns"] if meta else turn_index(snap["rows"]),
    }
