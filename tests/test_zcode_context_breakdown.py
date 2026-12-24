# -*- coding: utf-8 -*-
"""容量卡「估算占比」的后端：整形（src/harness/zcode_context_breakdown.py）、取数（HarnessSession.context_breakdown）、
接口（/ctx_breakdown）。

  · 与基座契约对账：细类别的清单、细类别到粗类别的映射、圆环的粗类别，三样都照契约文件里的字面量
  · 延迟加载的工具按名字判来源、占比合计恰为 100、0 值类别不出现、降序、明细并起来封顶
  · 应答的几种状态与空态形状；坏数据不抛；替身对这个方法的缺省剧本与真基座录到的形状一致
  · 取数：能问的判据、问的是基座会话号、不留上一份、进程不在时不问也不拉起；接口把应答原样交出去，拿不到也是 200

全程不起进程：取数与接口用替身客户端与一张内存里的会话表；经替身进程走完整条链的那一条在 test_zcode_session.py。
"""
import copy
import io
import logging
import os
import re

import pytest

from src.harness import routes as rt
from src.harness import session as sm
from src.harness import zcode_context_breakdown as bd
from src.harness import zcode_proto as zp
from tests.helpers import fake_zcode as fz

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_VENDOR_SRC = os.path.join(_ROOT, "vendor", "zcode", "packages", "shared", "src")
_CONTRACT = os.path.join(_VENDOR_SRC, "zcode-protocol-v4", "context-composition", "contract.ts")
_LEGACY = os.path.join(_VENDOR_SRC, "zcode-protocol-legacy-types.ts")


def _comp(categories, **kw):
    """基座的一份组成；categories 是线格式上的细类别列表。"""
    return dict({"phase": "request", "revision": 1, "measuredAt": 1, "tokenMethod": "estimated",
                 "model": {"providerId": "p", "modelId": "m", "contextWindow": 1000},
                 "estimatedTokens": sum(bd._count(c.get("tokens")) for c in categories if isinstance(c, dict)),
                 "categories": categories}, **kw)


def _eq(a, b, msg=None):
    assert a == b, msg or "%r != %r" % (a, b)


def _red(fn):
    """fn 里是一条该成立的断言；换坏之后它必须翻红（否则那条断言是空转）。"""
    with pytest.raises(AssertionError):
        fn()


def _ts(path):
    if not os.path.isfile(path):
        pytest.skip("这份工作树里没有带 vendor/zcode 的源码：%s" % path)
    return io.open(path, encoding="utf-8-sig").read()


def _body(src, head, tail="};"):
    """ts 里 `… = {` 到它配对的结尾之间的正文（对象字面量到 `};`，z.enum 的列表到 `]);`）。"""
    a = src.index(head)
    return src[a:src.index(tail, a)]


def _strings(body):
    return re.findall(r'"([a-z_]+)"', body)


def _pairs(body):
    return dict(re.findall(r'^\s*([a-z_]+):\s*"([a-z_]+)",?\s*$', body, re.M))


# ---------------------------------------------------------------- 与基座的契约对账

def test_the_projection_is_the_one_the_base_contract_declares(monkeypatch):
    """细类别的清单、细到粗的映射、圆环的粗类别与次序，三样都照基座契约文件里的字面量。基座升级后改了归类，这条先红——
    那时要跟着改 zcode_context_breakdown，不让它悄悄和基座的圆环对不上。"""
    contract, legacy = _ts(_CONTRACT), _ts(_LEGACY)
    fine = _strings(contract[contract.index("export const CONTEXT_COMPOSITION_CATEGORY_IDS = ["):
                               contract.index("] as const")])
    mapped = _pairs(_body(contract, "const USAGE_SOURCE_BY_CATEGORY"))
    coarse = _strings(_body(legacy, "export const zcodeContextUsageBreakdownSourceSchema", "]);"))
    # 先自检：三处都抽到了东西、抽全了（抽空了或抽漏了对账就成了空转）
    assert (len(fine), len(mapped), len(coarse)) == (11, 10, 7)
    assert len(set(fine)) == 11, "细类别没有重复"
    assert sorted(mapped) == sorted(k for k in fine if k != "deferred_tool_schemas"), "映射表覆盖除延迟工具外的全部细类别"
    assert len(set(coarse)) == 7, "粗类别没有重复"
    _eq(sorted(fine), sorted(bd._SOURCE))
    _eq(mapped, {k: v for k, v in bd._SOURCE.items() if v is not None})
    _eq(coarse, [cid for cid, _label in bd._COARSE])
    # 对照：映射表换坏一处，同一条断言必须翻红
    with monkeypatch.context() as mp:
        mp.setitem(bd._SOURCE, "reminders", "messages")
        _red(lambda: _eq(mapped, {k: v for k, v in bd._SOURCE.items() if v is not None}))


@pytest.mark.parametrize("fine,coarse", [
    ("system_prompt", "system_prompt"), ("meta_user_context", "meta_user_context"),
    ("skills", "skills"), ("tool_prompt", "tool_prompt"),
    ("system_tool_schemas", "system_tool_schemas"), ("mcp_tool_schemas", "mcp_tool_schemas"),
    ("app_tool_schemas", "system_tool_schemas"), ("reminders", "meta_user_context"),
    ("compact_summary", "messages"), ("messages", "messages"),
])
def test_a_fine_category_lands_in_the_coarse_category_the_base_ring_uses(fine, coarse):
    parts = bd.breakdown(_comp([{"id": fine, "tokens": 7, "items": [{"name": "x", "tokens": 7}]}]))["parts"]
    _eq([(p["id"], p["label"], p["tokens"], p["pct"]) for p in parts], [(coarse, bd._LABEL[coarse], 7, 100.0)])


# ---------------------------------------------------------------- 投影的细节

def test_deferred_tools_go_by_their_own_names(monkeypatch):
    """延迟加载的工具逐个条目按来源归。这里是没截断的样子：类别的 tokens 等于条目之和。判据照基座的
    parseMcpToolName：mcp__<服务名>__<工具名>；服务名是空的（mcp____odd）或切不出工具名（mcp__）都不算 MCP 工具。"""
    cats = [{"id": "deferred_tool_schemas", "tokens": 33, "items": [
        {"name": "mcp__fs__read", "tokens": 20}, {"name": "Bash", "tokens": 5},
        {"name": "mcp__", "tokens": 7}, {"name": "mcp____odd", "tokens": 1}]}]
    parts = bd.breakdown(_comp(cats))["parts"]
    _eq([(p["id"], p["tokens"]) for p in parts], [("mcp_tool_schemas", 20), ("system_tool_schemas", 13)])
    # 各类自己的明细按 token 降序
    _eq([it["name"] for p in parts for it in p["items"]], ["mcp__fs__read", "mcp__", "Bash", "mcp____odd"])
    with monkeypatch.context() as mp:
        mp.setattr(bd, "_tool_source", lambda _name: "system_tool_schemas")
        _red(lambda: _eq([p["id"] for p in bd.breakdown(_comp(cats))["parts"]],
                         ["mcp_tool_schemas", "system_tool_schemas"]))


_SUM = object()      # _deferred 的「没给类别大小」：按条目之和给（基座内存里的分解就是这个样子）


def _deferred(items, tokens=_SUM):
    """线格式上的延迟工具类别。tokens 显式给 None / 坏值也照给——测「类别大小读不出」的那几条要它。"""
    if tokens is _SUM:
        tokens = sum(i["tokens"] for i in items)
    return {"id": "deferred_tool_schemas", "tokens": tokens, "items": items}


def _roads(categories):
    """整形后各个粗类别的 (号, 大小)——延迟工具只会归到系统工具与 MCP 工具这两路。"""
    return [(p["id"], p["tokens"]) for p in bd.breakdown(_comp(categories))["parts"]]


def test_the_part_the_line_format_cut_off_is_put_back_on_the_biggest_item_s_road():
    """线格式的明细封顶 MAX_ITEMS 条、类别大小仍是全量：没进明细的那一部分要补回来，归到最大条目所在的那一路。
    截没截断，跟别的类别摆在一起算出的占比一个样。"""
    assert bd.MAX_ITEMS == 50
    # 51 个延迟工具，全是系统工具：基座按 token 降序带前 50 条，最小的那个没进明细、大小还在类别里
    tools = [{"name": "tool%02d" % i, "tokens": 100 + i} for i in range(50)] + [{"name": "tool_cut", "tokens": 7}]
    whole = sum(t["tokens"] for t in tools)
    in_memory = _deferred(tools)                              # 基座内存里的分解：条目全在
    on_the_wire = _deferred(tools[:bd.MAX_ITEMS], whole)      # 线格式：只带前 50 条
    assert len(on_the_wire["items"]) == bd.MAX_ITEMS
    assert on_the_wire["tokens"] > sum(i["tokens"] for i in on_the_wire["items"]), "这确实是截过的：类别大小大于条目之和"
    _eq(_roads([in_memory]), [("system_tool_schemas", whole)])
    _eq(_roads([on_the_wire]), [("system_tool_schemas", whole)], "被截掉的那一份补在最大条目那一路（系统工具）")
    with_messages = [{"id": "messages", "tokens": 3000}]
    _eq([(p["id"], p["tokens"], p["pct"]) for p in bd.breakdown(_comp(with_messages + [on_the_wire]))["parts"]],
        [(p["id"], p["tokens"], p["pct"]) for p in bd.breakdown(_comp(with_messages + [in_memory]))["parts"]],
        "占比构成：截没截断一个样")
    # 明细照旧只带进得来的那几条，不替被截掉的造条目
    _eq([len(p.get("items", [])) for p in bd.breakdown(_comp([on_the_wire]))["parts"]], [bd.MAX_ITEMS])
    # 最大条目是 MCP 工具：差额归它那一路。被截掉的那一个其实是系统工具——判不了，只能跟着最大的走：
    # 总额不失真，两路之间差一个被截条目的份额
    mixed = [{"name": "mcp__fs__read", "tokens": 900}] + [{"name": "tool%d" % i, "tokens": 10} for i in range(50)]
    _eq(_roads([_deferred(mixed)]), [("mcp_tool_schemas", 900), ("system_tool_schemas", 500)])
    _eq(_roads([_deferred(mixed[:bd.MAX_ITEMS], sum(t["tokens"] for t in mixed))]),
        [("mcp_tool_schemas", 910), ("system_tool_schemas", 490)])
    # 条目全空（线格式的 items 可缺、可空、也可全是坏条目）而类别有大小：差额自成一归，落在系统工具，没有明细
    for empty in (_deferred([], 40), {"id": "deferred_tool_schemas", "tokens": 40},
                  _deferred([{"tokens": 5}, {"name": "", "tokens": 6}, "junk"], 40)):
        _eq([(cid, s["tokens"], s["items"]) for cid, s in bd.project([empty]).items()],
            [("system_tool_schemas", 40, [])], empty)
    # 没截断（差额是 0）：只按条目归，不多出什么
    _eq(_roads([_deferred([{"name": "Bash", "tokens": 5}, {"name": "mcp__a__b", "tokens": 3}])]),
        [("system_tool_schemas", 5), ("mcp_tool_schemas", 3)])
    # 类别大小比条目之和还小、或者读不出：判不出有没有截断，不补也不扣
    for odd in (3, None, "x", -1):
        _eq(_roads([_deferred([{"name": "Bash", "tokens": 5}], odd)]), [("system_tool_schemas", 5)], odd)


def _project_without_the_rest(categories):
    """只按条目求和的投影：补差额之前的样子。"""
    out = {}

    def put(cid, tokens, items):
        slot = out.setdefault(cid, {"tokens": 0, "items": []})
        slot["tokens"] += tokens
        slot["items"].extend(items)

    for cat in categories or []:
        cid = str(cat.get("id") or "")
        items = [e for e in (bd._entry(it) for it in (cat.get("items") or [])) if e]
        if cid == "deferred_tool_schemas":
            for e in items:
                put(bd._tool_source(e["name"]), e["tokens"], [e])
            continue
        put(bd._SOURCE.get(cid, "meta_user_context"), bd._count(cat.get("tokens")), items)
    return {cid: slot for cid, slot in out.items() if slot["tokens"] > 0}


def test_without_putting_the_cut_off_part_back_the_shares_are_skewed(monkeypatch):
    """上一条的对照：差额不补的话，被截掉的那些就丢了——系统工具的占比被压低、别的类别被抬高，
    而明细看着还是齐的。同一组断言必须翻红。"""
    # 延迟工具多的小条目才会被截得很狠：线格式带最大的 50 条，另外 70 条小的不带
    kept = [{"name": "tool%02d" % i, "tokens": 10} for i in range(50)]
    cut = [{"name": "small%02d" % i, "tokens": 5} for i in range(70)]
    whole = sum(t["tokens"] for t in kept + cut)
    on_the_wire = _deferred(kept, whole)
    with_messages = [{"id": "messages", "tokens": 150}, on_the_wire]

    def shown():
        return [(p["id"], p["tokens"], p["pct"]) for p in bd.breakdown(_comp(with_messages))["parts"]]

    _eq(whole, 850, "样本自检：带上的 50 条共 500，被截掉的 70 条共 350")
    _eq(shown(), [("system_tool_schemas", 850, 85.0), ("messages", 150, 15.0)])
    with monkeypatch.context() as mp:
        mp.setattr(bd, "project", _project_without_the_rest)
        # 反例确实是反例：少了一截，占比跟着走样
        _eq(_roads(with_messages), [("system_tool_schemas", 500), ("messages", 150)])
        _eq([round(p, 1) for p in bd.shares([500, 150])], [76.9, 23.1])
        _red(lambda: _eq(_roads([on_the_wire]), [("system_tool_schemas", whole)]))
        _red(lambda: _eq(_roads(with_messages), [("system_tool_schemas", whole), ("messages", 150)]))
        # 明细照旧是齐的 50 条（消息本来就没有明细）：失真只出在类别的大小与占比上，看明细看不出来——所以钉的是那两样
        _eq([len(p.get("items", [])) for p in bd.breakdown(_comp(with_messages))["parts"]], [bd.MAX_ITEMS, 0])


def test_items_are_merged_sorted_and_capped_like_the_base_does(monkeypatch):
    """归到同一粗类别的条目并在一起（「其他」= 指令 + 提醒），按 token 降序，最多 MAX_ITEMS 条。"""
    many = [{"name": "tool%02d" % i, "tokens": i} for i in range(60)]            # 升序给，降序出
    cats = [{"id": "meta_user_context", "tokens": 70, "items": [{"name": "D:\\w\\AGENTS.md", "tokens": 70}]},
            {"id": "reminders", "tokens": 60, "items": many}]
    other = bd.breakdown(_comp(cats))["parts"][0]
    _eq((other["id"], other["tokens"]), ("meta_user_context", 130))
    _eq([it["name"] for it in other["items"][:3]], ["D:\\w\\AGENTS.md", "tool59", "tool58"])
    _eq(len(other["items"]), bd.MAX_ITEMS)
    _eq(bd.MAX_ITEMS, 50)
    with monkeypatch.context() as mp:
        mp.setattr(bd, "MAX_ITEMS", 60)
        _red(lambda: _eq(len(bd.breakdown(_comp(cats))["parts"][0]["items"]), 50))


def test_zero_categories_stay_out_and_tool_prompt_only_shows_when_it_has_tokens():
    """「工具说明」为 0 不显示、非 0 单列（用户拍板「按推荐」）。"""
    none = bd.breakdown(_comp([{"id": "tool_prompt", "tokens": 0}, {"id": "skills", "tokens": 4}]))["parts"]
    _eq([p["id"] for p in none], ["skills"])
    some = bd.breakdown(_comp([{"id": "tool_prompt", "tokens": 9}, {"id": "skills", "tokens": 4}]))["parts"]
    _eq([(p["id"], p["label"]) for p in some], [("tool_prompt", "工具说明"), ("skills", "技能")])


def test_junk_in_the_answer_does_not_break_the_shape():
    """基座以后才有的细类别归「其他」（丢掉的话占比凑不满）；坏条目当 0；同数按粗类别的固定顺序。"""
    cats = [{"id": "skills", "tokens": 3}, {"id": "from_a_newer_base", "tokens": 3}, "junk", None,
            {"id": "messages", "tokens": "9"}, {"id": "tool_prompt", "tokens": -4},
            {"id": "system_prompt", "tokens": 3, "items": "oops"}]
    parts = bd.breakdown(_comp(cats))["parts"]
    _eq([(p["id"], p["tokens"]) for p in parts],
        [("messages", 9), ("system_prompt", 3), ("meta_user_context", 3), ("skills", 3)])
    _eq([p["pct"] for p in parts], [50.0, 16.7, 16.7, 16.6])
    assert all("items" not in p for p in parts)


# ---------------------------------------------------------------- 占比

@pytest.mark.parametrize("tokens", [[1, 1, 1], [1, 1, 1, 1, 1, 1], [35351], [3, 3, 3, 1], [999, 1, 1, 1], []])
def test_shares_add_up_to_exactly_one_hundred(tokens):
    pct = bd.shares(tokens)
    _eq(round(sum(pct), 6), 100.0 if tokens else 0.0)
    assert all(round(p, 1) == p for p in pct), "各保留一位小数"
    assert all(p >= 0 for p in pct)
    # 合计对得上还不够：每一项离它应得的那份最多差一个十分位
    for p, t in zip(pct, tokens):
        assert abs(p - t * 100.0 / sum(tokens)) <= 0.1 + 1e-9, (p, t)


def test_rounding_each_share_on_its_own_would_leave_a_gap(monkeypatch):
    """上面那条的对照：各自四舍五入的话 [1, 1, 1] 合计 99.9（基座的圆环就是这样）——同一组断言必须翻红。"""
    def naive(toks):
        return [round(t * 100.0 / sum(toks), 1) for t in toks]

    _eq(round(sum(naive([1, 1, 1])), 6), 99.9)                # 先证明这个反例确实是反例
    with monkeypatch.context() as mp:
        mp.setattr(bd, "shares", naive)
        _red(lambda: _eq(round(sum(bd.shares([1, 1, 1])), 6), 100.0))


# ---------------------------------------------------------------- 应答形状

def test_the_recorded_answer_gives_the_parts_the_base_ring_would_show(fake_zcode):
    """替身里照真基座录到的那份（两轮对话之后、没挂 MCP）→ 五个粗类别，占比与在基座上按同一张投影表合出来的一样。"""
    out = bd.view("s1", {"composition": fake_zcode.COMPOSITION})
    _eq([(p["label"], p["pct"]) for p in out["parts"]],
        [("系统工具", 78.6), ("其他", 8.2), ("技能", 6.3), ("系统提示词", 5.6), ("消息", 1.3)])
    _eq(round(sum(p["pct"] for p in out["parts"]), 6), 100.0)
    _eq((out["phase"], out["revision"], out["estimatedTokens"], out["providerInputTokens"]),
        ("request", 9, 35351, 15606))
    other = out["parts"][1]
    _eq([it["name"] for it in other["items"]], ["D:\\work\\AGENTS.md", "agent_listing_delta", "environment"])
    assert "tool_prompt" not in [p["id"] for p in out["parts"]], "那次没录到工具说明：不出现"
    assert "mcp_tool_schemas" not in [p["id"] for p in out["parts"]], "那次没挂 MCP：不出现"


def test_the_answer_shape_for_ok_and_the_three_empty_states(monkeypatch):
    ok = bd.view("s1", {"composition": _comp([{"id": "messages", "tokens": 5}], revision=4, providerInputTokens=5)})
    _eq(sorted(ok), sorted(["ok", "sid", "state", "phase", "revision", "estimatedTokens",
                            "providerInputTokens", "parts"]))
    _eq((ok["ok"], ok["sid"], ok["state"], ok["phase"], ok["revision"]), (True, "s1", "ok", "request", 4))
    _eq([(p["id"], p["pct"]) for p in ok["parts"]], [("messages", 100.0)])
    draft = bd.view("s1", {"composition": _comp([{"id": "messages", "tokens": 5}], phase="draft-preview")})
    _eq((draft["phase"], draft["providerInputTokens"]), ("draft-preview", None))     # 预演相基座不给实报数

    empties = ({"composition": None}, {}, {"composition": "x"}, None, {"composition": {"categories": []}},
               {"composition": {"categories": [{"id": "skills", "tokens": 0}]}})
    for res in empties:
        _eq(bd.view("s1", res), {"ok": True, "sid": "s1", "state": "empty", "why": "not_running"})

    class NotFound(Exception):
        code = bd.METHOD_NOT_FOUND

    class Other(Exception):
        code = -32000

    shape = {"ok": True, "sid": "s1", "state": "empty"}
    _eq(bd.view("s1", err=NotFound("Method not found")), dict(shape, why="unsupported"))
    _eq(bd.view("s1", err=Other("boom")), dict(shape, why="failed"))
    _eq(bd.view("s1", err=RuntimeError("没有 code 的异常")), dict(shape, why="failed"))
    with monkeypatch.context() as mp:
        mp.setattr(bd, "METHOD_NOT_FOUND", -39999)
        _red(lambda: _eq(bd.view("s1", err=NotFound("Method not found"))["why"], "unsupported"))


def test_the_fake_base_answers_the_composition_query_like_the_real_one(fake_zcode):
    """替身的缺省剧本：回录到的那份组成（会话号换成请求里的）、每次一份新的、改坏不串；剧本能演出空态与方法不认识。"""
    from src.harness import zcode_proto as zp
    c = fake_zcode.FakeZcode(["node"], {}, "D:\\w")
    res = c.call(bd.METHOD, {"sessionId": "sess_ok"})
    comp = res["composition"]
    _eq(comp["sessionId"], "sess_ok")
    _eq(sum(cat["tokens"] for cat in comp["categories"]), comp["estimatedTokens"])
    _eq(c.called(bd.METHOD), [{"sessionId": "sess_ok"}])
    comp["categories"].clear()
    again = c.call(bd.METHOD, {"sessionId": "sess_ok"})
    _eq(len(again["composition"]["categories"]), 6, "改坏上一次的返回值不串")
    _eq(bd.view("s1", again)["state"], "ok")

    c.script[bd.METHOD] = {"composition": None}
    _eq(bd.view("s1", c.call(bd.METHOD, {"sessionId": "sess_ok"})),
        {"ok": True, "sid": "s1", "state": "empty", "why": "not_running"})
    c.script[bd.METHOD] = fake_zcode.refused(-32601, "Method not found", bd.METHOD)
    with pytest.raises(zp.ZcodeProtoError) as e:
        c.call(bd.METHOD, {"sessionId": "sess_ok"})
    _eq(bd.view("s1", err=e.value)["why"], "unsupported")


# ---------------------------------------------------------------- 取数与接口

_LOGGER = "src.harness.session"


class _Client:
    """会话对象上那个协议客户端的替身：记下问了什么；剧本给的是异常就抛，否则当结果回。"""

    def __init__(self, script=None):
        self.alive = True
        self.proc = object()
        self.calls = []
        self.script = script or (lambda _params: {"composition": copy.deepcopy(fz.COMPOSITION)})

    def call(self, method, params=None, timeout=None):
        self.calls.append((method, params, timeout))
        got = self.script(params)
        if isinstance(got, Exception):
            raise got
        return got


class _Session:
    """只带 context_breakdown 认得的那几样的会话对象；方法是会话类上那一个原样拿来用的。"""
    context_breakdown = sm.HarnessSession.context_breakdown

    def __init__(self, client, sid="s1", session_id="sess_1", alive=True):
        self.sid, self.session_id, self.alive = sid, session_id, alive
        self._zc = client
        self._proc = client.proc if client is not None else None
        self.revived = 0

    def revive_if_dead(self, *_a, **_k):
        self.revived += 1


def _live(script=None, **kw):
    """能问的样子：会话接上了、进程是它的、进程还在。"""
    return _Session(_Client(script), **kw)


def _warned(caplog):
    return [r.getMessage() for r in caplog.records
            if r.name == _LOGGER and r.levelno >= logging.WARNING]


class _Says:
    """会话对象的替身：接口问一次它交一次给定的应答。"""

    def __init__(self, sid, answer):
        self.sid, self.answer, self.asked = sid, answer, 0

    def context_breakdown(self):
        self.asked += 1
        return self.answer


class _Refused(Exception):
    def __init__(self, code):
        Exception.__init__(self, "没有这个方法")
        self.code = code


@pytest.fixture
def client(monkeypatch):
    """只挂 harness 蓝图的裸应用；会话表换成内存里的一张——不读档案、不建对象、不起进程。"""
    from flask import Flask
    table = {}
    monkeypatch.setattr(rt, "_get_or_create", table.get)
    app = Flask(__name__)
    app.register_blueprint(rt.harness_bp)
    app.config["TESTING"] = True
    c = app.test_client()
    c.table = table
    return c


def test_a_live_session_is_asked_on_its_base_session_id_and_keeps_no_copy():
    s = _live()
    out = s.context_breakdown()
    _eq(s._zc.calls, [(bd.METHOD, {"sessionId": "sess_1"}, bd.TIMEOUT_S)])
    _eq(out, bd.view("s1", {"composition": fz.COMPOSITION}))
    assert out["state"] == "ok" and out["phase"] == "request" and len(out["parts"]) == 5
    s._zc.script = lambda _p: {"composition": None}
    _eq(s.context_breakdown(), {"ok": True, "sid": "s1", "state": "empty", "why": "not_running"})
    _eq(len(s._zc.calls), 2, "不留上一份：基座每来一个请求组成就变，每次问都是新的")


@pytest.mark.parametrize("what", ["no_base_session", "no_client", "not_opened", "process_dead",
                                  "process_is_not_its_own"])
def test_nothing_is_asked_without_a_live_base_session_and_nothing_is_revived(what):
    """进程不在、会话没接上：回空态，一次都不问，也不去拉起进程——占比不是发消息的前提。"""
    s = _live()
    if what == "no_base_session":
        s.session_id = None
    elif what == "no_client":
        s._zc = None
    elif what == "not_opened":
        s.alive = False
    elif what == "process_dead":
        s._zc.alive = False
    else:
        s._proc = object()
    _eq(s.context_breakdown(), {"ok": True, "sid": "s1", "state": "empty", "why": "not_running"})
    _eq(s._zc.calls if s._zc is not None else [], [])
    _eq(s.revived, 0)


def test_a_base_without_the_method_is_unsupported_and_quiet(caplog):
    s = _live(lambda _p: zp.ZcodeProtoError(bd.METHOD_NOT_FOUND, "Method not found", method=bd.METHOD))
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        out = s.context_breakdown()
    _eq(out, {"ok": True, "sid": "s1", "state": "empty", "why": "unsupported"})
    _eq(_warned(caplog), [], "基座版本没有这个方法是正常的能力缺席：开一次卡记一次就成了噪音")


@pytest.mark.parametrize("raise_", [
    lambda m: zp.ZcodeProtoError("timeout", "5.0 秒内没有等到响应", method=m),
    lambda m: zp.ZcodeProtoError(-32000, "Session not found", method=m),
    lambda m: RuntimeError("没有 code 的异常"),
])
def test_a_query_that_fails_is_failed_and_says_so_once(raise_, caplog):
    """这一条也是上一条的对照：同一个日志器，真读失败时 caplog 收得到。"""
    s = _live(lambda _p: raise_(bd.METHOD))
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        out = s.context_breakdown()
    _eq(out, {"ok": True, "sid": "s1", "state": "empty", "why": "failed"})
    lines = _warned(caplog)
    _eq(len(lines), 1)
    assert "sid=s1" in lines[0]


def test_the_route_hands_over_whatever_the_session_says_and_never_fails(client):
    """正常与三种空态都是 200，应答原样；会话号原样带回去（前端靠它认这一份是不是当前会话的）。"""
    answers = {
        "s-ok": bd.view("s-ok", {"composition": fz.COMPOSITION}),
        "s-off": bd.view("s-off", res=None),
        "s-old": bd.view("s-old", err=_Refused(bd.METHOD_NOT_FOUND)),
        "s-bad": bd.view("s-bad", err=RuntimeError("boom")),
    }
    for sid, answer in answers.items():
        client.table[sid] = _Says(sid, answer)
        r = client.get("/api/harness/ctx_breakdown?sid=" + sid)
        _eq((r.status_code, r.get_json()), (200, answer))
    assert [a["state"] for a in answers.values()] == ["ok", "empty", "empty", "empty"]
    assert [a.get("why") for a in answers.values()] == [None, "not_running", "unsupported", "failed"]
    _eq([(x.sid, x.asked) for x in client.table.values()], [("s-ok", 1), ("s-off", 1), ("s-old", 1), ("s-bad", 1)])


def test_an_unknown_session_is_not_found_and_the_route_only_takes_gets(client):
    """会话不在表里（空号、乱给的号）→ 404，与 /ctx 同一句话；只收 GET。"""
    for query in ("", "?sid=", "?sid=nope"):
        r = client.get("/api/harness/ctx_breakdown" + query)
        _eq((r.status_code, r.get_json()), (404, {"ok": False, "err": "会话不存在"}))
    client.table["s1"] = _Says("s1", bd.view("s1", res=None))
    _eq(client.post("/api/harness/ctx_breakdown?sid=s1").status_code, 405)
    _eq(client.table["s1"].asked, 0, "不是 GET 不到会话对象跟前")
    _eq(client.get("/api/harness/ctx_breakdown?sid=%20s1%20").status_code, 200, "会话号两头的空白不计")


def test_from_the_route_to_the_base_and_back_in_one_piece(client):
    """接口拿到的是会话对象问出来的那一份：接口收到的会话号原样回，问基座用的是基座会话号。"""
    client.table["s1"] = _live()
    r = client.get("/api/harness/ctx_breakdown?sid=s1")
    _eq(r.status_code, 200)
    j = r.get_json()
    _eq((j["ok"], j["sid"], j["state"]), (True, "s1", "ok"))
    _eq([p["label"] for p in j["parts"]], ["系统工具", "其他", "技能", "系统提示词", "消息"])
    _eq(client.table["s1"]._zc.calls, [(bd.METHOD, {"sessionId": "sess_1"}, bd.TIMEOUT_S)])
    client.table["s1"].alive = False
    _eq(client.get("/api/harness/ctx_breakdown?sid=s1").get_json(),
        {"ok": True, "sid": "s1", "state": "empty", "why": "not_running"})
    _eq(len(client.table["s1"]._zc.calls), 1)
