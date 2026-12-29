# -*- coding: utf-8 -*-
"""本工程给每个模型写的思考档位与映射（zcode_launch_cfg.MODEL_LEVELS）必须与 ZCode 基座随包的内置规则对得上。

基座的规则是叠加的：内置在前、个人配置在后，按字段整个替换。本工程给每个模型写死的规则盖在内置
之上——写错了（少一档、映射不一样）基座不会替我们补，界面上点「最高」发出去的可能就不是最高。
所以拿随包的内置规则（vendor/zcode/config/provider/zcode-builtin.json）按基座自己的叠加算法
（packages/provider/src/config/model-config.ts 的 ModelConfigRules.resolve）算一遍每个模型该有的档位与
映射，与本工程写的逐个比：

  · 命中了专属档位规则的模型：档位与映射都要一致（映射去掉空白后逐字比）
  · 只命中兜底规则的模型（MiniMax、豆包、阶跃）：档位要一致（两档开关）；映射允许不同，但模型名必须在
    登记名单里——内置兜底「开」时发 adaptive 思考与 effort，这些上游认不认没有实跑过，本工程保持不发。
    模板表新加了只命中兜底的模型而没登记：红，提醒人来定
  · 上面这条比对只叠了按模型名匹配的两层。它成立的前提钉在这里：按端点地址匹配的那一层
    （providerSiteRules）落不到模板表任何一家的端点上，按模板匹配的那一层（templateModelRules）
    落不到本工程建的 provider 上。哪一层落得上，比对就少叠了一层，要把那一层纳入 builtin_levels 再比

内置规则有远程同步：随包基线换了这里会红，提醒人工同步。只读、不起进程、不联网。"""
import json
import os
import re
import sys
from urllib.parse import urlsplit, urlunsplit

import pytest

from src.harness import ai_providers as ap  # noqa: E402
from src.harness import zcode_launch_cfg as zl  # noqa: E402

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILTIN = os.path.join(_ROOT, "vendor", "zcode", "config", "provider", "zcode-builtin.json")
API = "anthropic-messages"          # 本工程给 ZCode 建的 provider 都走这个接口
CATCH_ALL = ".*"                    # 基座兜底规则的模型名匹配
SWITCH = ("disabled", "enabled")
# 只命中兜底规则、映射有意与内置不同的模型（见模块说明）
FALLBACK_ONLY = {
    "MiniMax-M3.1-Flash", "MiniMax-M3.1-Flash-Preview",
    "doubao-seed-2-1-pro-260915", "doubao-seed-2-1-lite-260915", "doubao-seed-evolving",
    "doubao-seed-2-1-turbo-260628", "step-5-preview", "step-3.7-flash",
}
_ME = sys.modules[__name__]


def _matches(pattern, value):
    return re.search(r"^(?:%s)$" % pattern, value, re.I) is not None


def builtin_levels(doc, model_id, api_type=API):
    """按基座的叠加算法算一个模型的档位与映射：(values, map, 命中过的专属档位规则)。只叠加内置里按
    模型名匹配的两组：modelRules → modelApiRules；后叠的规则按字段覆盖前面的（values、map 整个替换，
    没写的字段保留前面的）。只有写了 values 或 map 的才算「专属档位规则」——有的规则按模型名收窄，
    改的却是别的字段，不算。"""
    values, mapping, own = None, None, []
    for kind in ("modelRules", "modelApiRules"):
        for r in (doc["config"]["modelConfigRules"].get(kind) or []):
            if not _matches(r["modelMatch"], model_id):
                continue
            if kind == "modelApiRules" and r.get("apiTypeMatch") is not None \
                    and not _matches(r["apiTypeMatch"], api_type):
                continue
            spec = ((r.get("config") or {}).get("optionSpecs") or {}).get("reasoningLevel") or {}
            wrote = "values" in spec or "map" in spec
            if "values" in spec:
                values = list(spec["values"])
            if "map" in spec:
                mapping = spec["map"]
            if wrote and r["modelMatch"] != CATCH_ALL:
                own.append("%s:%s" % (kind, r["modelMatch"]))
    return tuple(values or ()), mapping, own


def template_models():
    """模板表里的 (供应商名, 模型名)。"""
    for p in ap.PROVIDERS:
        for m in p.get("models") or []:
            name = m.get("id") if isinstance(m, dict) else (m[0] if isinstance(m, (tuple, list)) else m)
            yield p.get("name"), str(name)


def _norm(text):
    return "".join(str(text or "").split())


def _builtin_doc():
    with open(BUILTIN, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def mismatches(levels_of, doc=None):
    """逐模型比对的结论：一行一条差异（空 = 全对得上）。levels_of 是被检的函数（对照时换成写错的替身）。"""
    doc = doc or _builtin_doc()
    out = []
    for vendor, mid in template_models():
        values, mapping, own = builtin_levels(doc, mid)
        mine_values, mine_map = levels_of(mid)
        same_values = tuple(mine_values) == values
        if not same_values:
            out.append("%s %s：档位本工程写的是 %s，基座内置是 %s"
                       % (vendor, mid, ",".join(mine_values), ",".join(values)))
        if _norm(mine_map) == _norm(mapping):
            continue
        if own:
            out.append("%s %s：映射与基座内置的不一样" % (vendor, mid))
        elif not same_values or tuple(mine_values) != SWITCH or mid not in FALLBACK_ONLY:
            out.append("%s %s：只命中基座的兜底规则、映射又与它不同，没登记——实跑确认后登记进来，"
                       "或者改成与兜底一致" % (vendor, mid))
    for gone in sorted(FALLBACK_ONLY - {m for _v, m in template_models()}):
        out.append("登记名单里的 %s 已经不在模板表里了：把名字删掉" % gone)
    return out


def test_our_levels_match_the_bundled_builtin_rules():
    assert mismatches(zl.levels_of) == []


def test_every_template_model_is_actually_checked():
    """空结果自检：确实比了模板表里的每一个模型，而且里面有三档的、带关的四档的、只命中兜底的——
    比对函数对这几种形态都看得见。"""
    doc = _builtin_doc()
    rows = {m: builtin_levels(doc, m) for _v, m in template_models()}
    assert len(rows) >= 15, len(rows)
    shapes = {v for v, _m, _o in rows.values()}
    assert {("low", "high", "max"), ("disabled", "low", "high", "max"), ("low", "medium", "xhigh"),
            ("enabled",), SWITCH} <= shapes, shapes
    assert rows["GLM-5.3-Flash"][0] == ("low", "high", "max") and rows["GLM-5.3-Flash"][2]
    assert any(not own for _v, _m, own in rows.values()), "有只命中兜底规则的模型"
    # MiniMax 有一条按模型名收窄的规则，改的不是档位：它仍算只命中兜底的
    assert rows["MiniMax-M3.1-Flash"][2] == [] and rows["kimi-k2.6"][2], "兜底与专属档位规则分得清"


def _one(mid, values, mapping):
    """只把 mid 这一个模型的档位表换掉的替身。"""
    return lambda m: ((values, mapping) if m == mid else zl.levels_of(m))


@pytest.mark.parametrize("levels_of,needle", [
    (_one("GLM-5.3-Flash", SWITCH, zl.MAP_THINKING), "GLM-5.3-Flash：档位本工程写的是 disabled,enabled，基座内置是 low,high,max"),
    (_one("GLM-5.3-Flash", ("low", "medium", "high"), zl._EFFORT_ON), "GLM-5.3-Flash：档位"),
    (_one("GLM-5.3-Flash", ("low", "high", "max"), zl.MAP_THINKING), "GLM-5.3-Flash：映射与基座内置的不一样"),
    (_one("qwen3.8-max", ("low", "medium", "xhigh"), zl._EFFORT_ONLY), "qwen3.8-max：映射与基座内置的不一样"),
    (_one("deepseek-flash", ("disabled", "low", "high"), zl._EFFORT_OFF_ON), "deepseek-flash：档位"),
    (_one("kimi-k2.7-code", ("enabled",), zl._SWITCH), "kimi-k2.7-code：映射与基座内置的不一样"),
    (_one("step-5-preview", ("low", "high", "max"), zl._EFFORT_ON), "step-5-preview：档位"),
    (_one("MiniMax-M3.1-Flash", ("low", "high", "max"), zl._EFFORT_ON), "MiniMax-M3.1-Flash：档位"),
])
def test_the_comparison_catches_a_wrong_table(levels_of, needle):
    """对照（变异）：把档位表写坏——少一档、多一档、映射换成别的、兜底模型多写档——比对必须报出是哪个模型。"""
    out = mismatches(levels_of)
    assert out and any(needle in line for line in out), out


def test_an_unregistered_fallback_model_is_flagged(monkeypatch):
    """对照（变异）：模板表新加一个只命中兜底规则的模型，没登记——必须报，提醒人来定映射跟不跟兜底。
    登记了就不报。"""
    extra = {"name": "新来的", "models": [{"id": "brand-new-model", "ctx": 1000000}]}
    monkeypatch.setattr(ap, "PROVIDERS", list(ap.PROVIDERS) + [extra])
    assert any("brand-new-model" in line and "没登记" in line for line in mismatches(zl.levels_of))
    monkeypatch.setattr(_ME, "FALLBACK_ONLY", FALLBACK_ONLY | {"brand-new-model"})
    assert not [line for line in mismatches(zl.levels_of) if "brand-new-model" in line]


def test_a_registered_name_that_left_the_table_is_flagged(monkeypatch):
    """对照（变异）：登记名单里的模型从模板表里拿掉了——提醒删名字，名单不长草。"""
    monkeypatch.setattr(_ME, "FALLBACK_ONLY", FALLBACK_ONLY | {"早已下线的模型"})
    assert any("早已下线的模型" in line for line in mismatches(zl.levels_of))


# ---------------------------------------------------------------- 站点层与模板层的前提


def _rule_base(url):
    """端点地址按基座比对前的规范化来写（normalizeBaseURLForRuleMatch）：主机小写、去掉默认端口、
    路径末尾的斜杠去掉。"""
    u = urlsplit(str(url or ""))
    host = (u.hostname or "").lower()
    default = {"https": 443, "http": 80}.get(u.scheme.lower())
    netloc = host if u.port in (None, default) else "%s:%d" % (host, u.port)
    return urlunsplit((u.scheme.lower(), netloc, u.path.rstrip("/"), u.query, u.fragment))


def _matches_exact(pattern, value):
    """区分大小写的整串匹配：基座比接口类型与端点地址用的是这一种（只有模型名不分大小写）。"""
    return re.search(r"^(?:%s)$" % pattern, str(value)) is not None


def template_sites():
    """模板表每家的 (供应商名, 端点地址)。本工程给 ZCode 建的 provider 都走 anthropic-messages 这一种接口。"""
    for p in ap.PROVIDERS:
        yield p.get("name"), p.get("base_url")


def _wrote_levels(rule):
    spec = ((rule.get("config") or {}).get("optionSpecs") or {}).get("reasoningLevel") or {}
    return "values" in spec or "map" in spec


def site_rules_that_reach_us(doc=None):
    """内置里按端点地址匹配、又写了档位的规则当中，会落到模板表某一家端点上的那些条：
    (供应商名, 规则的 modelMatch, baseUrlMatch)。基座对这一层是「模型名、接口类型、端点地址」三者都
    对上才叠；这里只看后两个——端点对上了就该有人看一眼，不管它点的是哪个模型。"""
    doc = doc or _builtin_doc()
    out = []
    for r in doc["config"]["modelConfigRules"].get("providerSiteRules") or []:
        if not _wrote_levels(r):
            continue
        if r.get("apiTypeMatch") is not None and not _matches_exact(r["apiTypeMatch"], API):
            continue
        for vendor, base in template_sites():
            if _matches_exact(r["baseUrlMatch"], _rule_base(base)):
                out.append((vendor, r["modelMatch"], r["baseUrlMatch"]))
    return out


def test_no_site_level_rule_reaches_any_of_our_endpoints():
    """站点层的前提：内置里按端点地址匹配、又写了档位的规则，一条都落不到模板表任何一家的端点上。
    落得到就红——那时 builtin_levels 少叠了一层，要把 providerSiteRules 纳入叠加再比。"""
    doc = _builtin_doc()
    wrote = [r for r in doc["config"]["modelConfigRules"].get("providerSiteRules") or [] if _wrote_levels(r)]
    assert len(wrote) >= 36, len(wrote)       # 空结果自检：这一层确实看了，而且里面写了档位的不少
    assert site_rules_that_reach_us(doc) == []


def test_a_site_rule_on_our_endpoint_is_flagged():
    """对照（变异）：往内置里添站点层规则——端点正好是模板表头一家的必须报出是哪家（写没写接口类型
    都一样）；接口类型不是本工程用的那一种的、端点不沾边的，不算。"""
    doc = _builtin_doc()
    rules = doc["config"]["modelConfigRules"]["providerSiteRules"]
    vendor, base = next(iter(template_sites()))
    ours, level = re.escape(_rule_base(base)), {"values": ["low", "high"]}
    doc["config"]["modelConfigRules"]["providerSiteRules"] = rules + [
        {"modelMatch": ".*", "apiTypeMatch": API, "baseUrlMatch": ours,
         "config": {"optionSpecs": {"reasoningLevel": level}}},
        {"modelMatch": ".*", "baseUrlMatch": ours, "config": {"optionSpecs": {"reasoningLevel": {"map": "{}"}}}},
        {"modelMatch": ".*", "apiTypeMatch": "openai-chat-completions", "baseUrlMatch": ours,
         "config": {"optionSpecs": {"reasoningLevel": level}}},
        {"modelMatch": ".*", "apiTypeMatch": API, "baseUrlMatch": r"https://nowhere\.example/v1/?",
         "config": {"optionSpecs": {"reasoningLevel": level}}},
    ]
    assert site_rules_that_reach_us(doc) == [(vendor, ".*", ours), (vendor, ".*", ours)]
    assert site_rules_that_reach_us(_builtin_doc()) == [], "不动内置：一条都不落"


def test_our_providers_are_not_bound_to_a_base_template():
    """模板层的前提：内置里按模板匹配的那一组（templateModelRules）只落到挂在某个基座模板上的 provider
    （比的是 templateId 与 modelId）。本工程给 ZCode 建的 provider 不带 templateId——哪天带上了，这一组
    也会叠上来，要把它们纳入 builtin_levels。"""
    doc = _builtin_doc()
    templates = doc["config"]["modelConfigRules"].get("templateModelRules") or []
    assert templates and all("templateId" in r and "modelId" in r for r in templates), "模板层比的就是这两个键"
    assert any(_wrote_levels(r) for r in templates), "这一层里写了档位的不少"
    prof = {"name": "守卫用", "provider": "bigmodel",
            "settings": {"env": {"ANTHROPIC_BASE_URL": "https://guard.example/anthropic",
                                 "ANTHROPIC_AUTH_TOKEN": "sk-guard-0001",
                                 "ANTHROPIC_MODEL": "glm-5.3-flash"}}}
    for via, entry in (("direct", None), ("route", ("http://127.0.0.1:37349/r/guard00001", "t" * 40))):
        out = zl.build_provider_config(prof, "glm-5.3-flash", "max", via=via, entry=entry)
        rule = out["config"]["providerConfigRules"]["providerRules"][0]
        assert rule.get("templateId") is None, rule
        assert rule["config"]["api"]["type"] == API
