# -*- coding: utf-8 -*-
"""容量卡的「估算占比」：把基座对 v4/conversation/contextComposition 的应答整形成界面要的形状。

基座自己算每一次请求的上下文由哪些部分组成——11 个细类别各多少估算 token，与它画输入框用量圆环用的是
同一份数据。这里不自己估，也不拿字符数折算：细类别到圆环粗类别的投影照基座的公开契约
（vendor/zcode/packages/shared/src/zcode-protocol-v4/context-composition/contract.ts）。占比是粗类别的
估算 token 占全部估算 token 的比例（用户拍板「按推荐」：总量条仍是服务商实报的数，下面另加一条标明
「估算占比」的分段条）。

token 是基座估出来的，不是服务商量的——实测估算值是实报的两倍多。占比只当相对构成看，不与总量条的数对账。

纯函数，不碰会话、不发请求：取数在 HarnessSession.context_breakdown，接口在 routes 的 /ctx_breakdown。
应答的 state 有两种：
  "ok"     拿到了。phase 是 request（最近一次请求的组成）或 draft-preview（按当前模型预演的下一个请求），
           parts 是粗类别，按占比降序
  "empty"  没有可显示的，why 说明是哪一种：not_running（会话不在基座内存里、还没选模型，或一次请求都还没
           发生）、unsupported（这个基座版本不认识这个方法）、failed（查询出错）
"""

METHOD = "v4/conversation/contextComposition"
METHOD_NOT_FOUND = -32601        # JSON-RPC 的「方法不存在」，与 zcode_proto.METHOD_NOT_FOUND 同值
MAX_ITEMS = 50                   # 每个类别最多带多少条明细（基座线格式的上限）
TIMEOUT_S = 5.0                  # 一次请求最多等多久：预演相要基座现算一遍组成，会顺带去连 MCP 服务

# 圆环的粗类别与界面上的名字，顺序照基座的 CONTEXT_USAGE_SOURCE_ORDER
_COARSE = (
    ("system_prompt", "系统提示词"),
    ("meta_user_context", "其他"),
    ("skills", "技能"),
    ("tool_prompt", "工具说明"),
    ("system_tool_schemas", "系统工具"),
    ("mcp_tool_schemas", "MCP 工具"),
    ("messages", "消息"),
)
_LABEL = dict(_COARSE)
_ORDER = {cid: i for i, (cid, _label) in enumerate(_COARSE)}

# 细类别 → 圆环的粗类别，照基座的 USAGE_SOURCE_BY_CATEGORY。页面工具归系统工具、提醒归「其他」、
# 压缩摘要归消息，都是基座圆环的既有归类。延迟加载的工具不整类归，逐个条目按来源归（_tool_source）。
# 基座以后认不得的细类别也归「其他」：丢掉的话占比就凑不满
_SOURCE = {
    "system_prompt": "system_prompt",
    "meta_user_context": "meta_user_context",
    "skills": "skills",
    "tool_prompt": "tool_prompt",
    "system_tool_schemas": "system_tool_schemas",
    "mcp_tool_schemas": "mcp_tool_schemas",
    "app_tool_schemas": "system_tool_schemas",
    "deferred_tool_schemas": None,
    "reminders": "meta_user_context",
    "compact_summary": "messages",
    "messages": "messages",
}


def _count(v):
    """非负整数；读不出、负数一律当 0。"""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def _tool_source(name):
    """延迟加载的工具归哪一类。线格式上的条目只有名字和大小，不带工具来源，只能照基座的判据认名字：
    是 MCP 工具名的格式（mcp__<服务名>__<工具名>）就归 MCP 工具，其余归系统工具。"""
    text = str(name or "")
    parts = text.split("__")
    return "mcp_tool_schemas" if text.startswith("mcp__") and len(parts) >= 3 and parts[1] \
        else "system_tool_schemas"


def _entry(item):
    if not isinstance(item, dict) or not item.get("name"):
        return None
    return {"name": str(item["name"]), "tokens": _count(item.get("tokens"))}


def project(categories):
    """细类别 → 圆环的粗类别：{粗类别: {"tokens": n, "items": [条目…]}}，只留估算 token 非 0 的。
    延迟加载的工具逐个条目按来源归。基座在内存里的分解，这一类的类别大小就是条目之和，它的圆环也这么投影；
    线格式不是——明细封顶 MAX_ITEMS 条（空名的条目还不带），类别大小仍是全量。所以没进明细的那一部分要按差额补回来，
    归到最大条目所在的那一路：被截掉的条目连名字都没了、判不了来源，这是做得到的最近似。"""
    out = {}

    def put(cid, tokens, items):
        slot = out.setdefault(cid, {"tokens": 0, "items": []})
        slot["tokens"] += tokens
        slot["items"].extend(items)

    for cat in categories or []:
        if not isinstance(cat, dict):
            continue
        cid = str(cat.get("id") or "")
        items = [e for e in (_entry(it) for it in (cat.get("items") or [])) if e]
        if cid == "deferred_tool_schemas":
            for e in items:
                put(_tool_source(e["name"]), e["tokens"], [e])
            # 条目全空时没有可依附的：差额自成一归，落在缺省的那一路（系统工具）
            rest = _count(cat.get("tokens")) - sum(e["tokens"] for e in items)
            top = max(items, key=lambda e: e["tokens"]) if items else None
            if rest > 0:
                put(_tool_source(top["name"] if top else ""), rest, [])
            continue
        put(_SOURCE.get(cid, "meta_user_context"), _count(cat.get("tokens")), items)
    return {cid: slot for cid, slot in out.items() if slot["tokens"] > 0}


def shares(tokens):
    """把 100% 分给各类别，各保留一位小数，合计恰为 100.0。各自四舍五入的话合计会是 99.9 或 100.1
    （基座的圆环就是这样），分段条铺不满或溢出一丝；所以先把整的十分位发下去，余下的几个 0.1
    给小数部分最大的那几家。返回与 tokens 等长的百分比列表。"""
    total = sum(tokens)
    if total <= 0:
        return [0.0] * len(tokens)
    units = [t * 1000 // total for t in tokens]
    left = 1000 - sum(units)
    by_frac = sorted(range(len(tokens)), key=lambda i: (-(tokens[i] * 1000 % total), i))
    for i in by_frac[:left]:
        units[i] += 1
    return [u / 10.0 for u in units]


def breakdown(composition):
    """基座的一份组成（{phase, revision, estimatedTokens, providerInputTokens?, categories}）→ 接口的 breakdown。
    parts 按估算 token 降序，同数按粗类别的固定顺序；每类的明细按 token 降序、最多 MAX_ITEMS 条。"""
    slots = project(composition.get("categories"))
    ids = sorted(slots, key=lambda cid: (-slots[cid]["tokens"], _ORDER.get(cid, len(_ORDER))))
    parts = []
    for cid, pct in zip(ids, shares([slots[cid]["tokens"] for cid in ids])):
        items = sorted(slots[cid]["items"], key=lambda e: -e["tokens"])[:MAX_ITEMS]
        part = {"id": cid, "label": _LABEL.get(cid, cid), "tokens": slots[cid]["tokens"], "pct": pct}
        if items:
            part["items"] = items
        parts.append(part)
    out = {"state": "ok", "phase": composition.get("phase"), "revision": _count(composition.get("revision")),
           "estimatedTokens": _count(composition.get("estimatedTokens")) or None,
           "providerInputTokens": _count(composition.get("providerInputTokens")) or None,
           "parts": parts}
    return out


def view(sid, res=None, err=None):
    """/ctx_breakdown 的应答。res 是基座对 METHOD 的应答（{composition: …}），err 是那次调用抛出的异常，
    二者给其一。读不到占比不算请求失败：一律 ok=True，用 state 区分。"""
    if err is not None:
        why = "unsupported" if getattr(err, "code", None) == METHOD_NOT_FOUND else "failed"
        return {"ok": True, "sid": sid, "state": "empty", "why": why}
    comp = res.get("composition") if isinstance(res, dict) else None
    if not isinstance(comp, dict):
        return {"ok": True, "sid": sid, "state": "empty", "why": "not_running"}
    out = breakdown(comp)
    if not out["parts"]:
        # 在内存里，可一次请求都没有、预演也算不出东西：对用户是同一回事
        return {"ok": True, "sid": sid, "state": "empty", "why": "not_running"}
    return dict(ok=True, sid=sid, **out)
