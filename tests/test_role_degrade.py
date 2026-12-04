# -*- coding: utf-8 -*-
"""角色化测试第 4 层 4a：移走一个域，其余照常起（积木 2.0 的热插拔验收）。

设计：docs/设计_角色化测试_2026-12-04.md 第四节。第 1~3 层验的是「域都在时每个角色
是什么样」；这里验「少一个域时其余的部分还成不成立」——在沙箱副本里把 ``src/<域>/``
挪走，走真实入口，每一项都恰好等于「从声明推导出的、减去该域与它的级联之后的样子」。

| D1 | 入口不崩溃 |
| D2 | 已挂载插件、能力表（含提供方）、蓝图恰好等于声明减去该域与级联 |
| D3 | load_errors 恰好每个被级联的插件一条、点名缺的依赖；被移走的域自己不记错 |
| D4 | 规则集合恰好等于基线减去被移走插件与被级联插件的规则 |
| D5 | 被移走插件的接口 404；其余只读接口与基线一致 |
| D6 | 第 3 层登记的跨进程依赖点，在目标域被移走的进程里再调用一次，行为等于登记的降级预期 |

与前三层同一个纪律：期望值从声明（``registry.load_all(strict=True)``）与域都在时的那份
报告推导，比对全是恰好相等；接口路径、插件名的字面清单只出现在下面两处登记里。

**登记只有两类**，都是「钉住现状 + 转绿即提示」——拆 ``server.py`` 之后它们必须过期：
- ``KNOWN_D1_CRASH``：入口崩溃的已知例外；
- ``KNOWN_D5_500``：``server.py`` 手写路由里函数体内直接 import 被移走域的接口（现状 500）。

**移走怎么做**：模块级共用的沙箱副本（src / skills / web / ico），把 ``src/<域>/`` 改名
挪到副本根下的 ``.moved/``（不删除），子进程跑完挪回。改名一律走
``app_state.replace_retry(op=os.rename)``（AGENTS.md：不裸调 os.rename）。

**D6 的降级预期从哪来**：第 3 层登记表（tests/helpers/role_behavior.py 的 REG）每条的
``lack``，写的是源码里目标模块导入失败时的那个分支。域都在的时候这些保护分支一次都
不会走——坏没坏只有这里看得到。

**为什么关掉 W5**：这一层验的是「其余照常起」，不是 W5。移走 doc 时 W5 的第一行
``from src.doc import doc_tools`` 会抛——那是「入口之后的步骤失败」，不是入口崩溃
（role_child 把两者分开记；这里有一条真实进程的反向自检钉着这个区分）。
"""
import ast
import collections
import contextlib
import copy
import importlib.util
import os
import re
import shutil

from werkzeug.exceptions import MethodNotAllowed, NotFound
from werkzeug.routing import Map, Rule

# AGENTS.md：起子进程的测试文件要在顶部显式设血缘标记（第二道）
os.environ.setdefault("FC_TEST_CHILD", "1")

import pytest  # noqa: E402


def _runner():
    """按路径加载共用的启动器（不依赖 pytest 的 import 模式；conftest.py 的夹具
    role_results 用的也是它）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("_role_runner_for_degrade",
                                                  os.path.join(here, "helpers", "role_runner.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


RUN = _runner()
ROOT, TEMP_ROOT = RUN.ROOT, RUN.TEMP_ROOT
_inside = RUN._inside
# 蓝图比对（声明是实际挂载序的子序列、多出来的只能是登记在册的例外）复用第 1 层的，
# 不另写一个
_SMOKE = RUN.load(os.path.join(ROOT, "tests", "test_role_smoke.py"), "_role_smoke_for_degrade")
check_blueprints = _SMOKE.check_blueprints
# D6 的执行器（按依赖点直接调用的那组调用器）与第 3 层的登记表
TRIG = RUN.load(os.path.join(ROOT, "tests", "helpers", "role_triggers.py"), "_role_triggers_for_degrade")

OFFLOAD = ("main", "worker")        # 4a 的范围（设计稿第四节：10 个域 × 2 个角色）
SANDBOX_DIRS = ("src", "skills", "web", "ico")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyd", "*.c", "_fcpk_key.py")

# ---- 登记：已知不成立（转绿即提示，由人删登记）--------------------------------------
# 原因写在 server.py 的手写路由上：处理函数在**函数体内**直接 import 被移走域的模块。
# 路由下沉到各域的插件之后，移走域 → 404，D1 / D5 报「登记过期」。
#
# D1：{(域, 角色): (原因, 异常类型, 异常文本里必须点到的模块)}
# 批 3（2026-12-04）拆完 server.py：原登记的 ("term", "main")「组装根导入期直接引用
# 业务域」已随路由下沉转绿（这正是设计稿第六节的验收判据），登记清空。
KNOWN_D1_CRASH = {}
# D5：{(域, 角色): {接口: 原因}}——现状是 500
# 批 3（2026-12-04）拆完 server.py：原登记的三组「handler 函数体内直接 import 被移走
# 域的接口（现状 500）」全部过期——skills/snip/mcp 路由归 harness-browser、data_dir
# 归 res、update 归 sys，路由跟域走：挪走域时它们是 404（不在探活清单，不需要登记）。
KNOWN_D5_500 = {}


# ---------------------------------------------------------------------
# 期望值：只从声明推导
# ---------------------------------------------------------------------

_CACHE = {}


def declarations():
    """全集声明（源码在测试进程里不会变；discover 给每个插件填 domain）。"""
    if "decl" not in _CACHE:
        from src.core.registry import load_all
        decl = load_all(process=None, strict=True)
        assert decl, "空转：registry.load_all(strict=True) 没有发现任何插件"
        _CACHE["decl"] = decl
    return _CACHE["decl"]


def domains():
    """有插件声明的域（core 是框架本身，不在移走的范围）。"""
    if "domains" not in _CACHE:
        ds = sorted({p.capability_domain() for p in declarations()})
        assert ds, "空转：从声明里推不出任何域"
        for d in ds:
            assert os.path.isdir(os.path.join(ROOT, "src", d)), "声明里的域 src/%s/ 不存在" % d
        _CACHE["domains"] = ds
    return _CACHE["domains"]


def plugins_of(domain, role):
    """声明在某个域里、并且**跑在 role 进程里**的插件名集合（domain=None 时为空）。
    不在该进程的插件列进去只会误导——它们本来就不在，谈不上「消失」。"""
    if domain is None:
        return set()
    return {p.name for p in declarations()
            if p.capability_domain() == domain and p.process in (role, "both")}


def blueprint_owners():
    """{蓝图名: 插件名}：各插件声明的 + 插件 setup 里注册的例外（登记在 role_child.SETUP_REGISTERED）。"""
    if "bp_owner" not in _CACHE:
        out = {}
        for p in declarations():
            for bp in p.all_blueprints():
                assert out.get(bp.name, p.name) == p.name, (
                    "蓝图 %s 被两个插件声明：%s / %s" % (bp.name, out.get(bp.name), p.name))
                out[bp.name] = p.name
        for name, owner in RUN.SETUP_REGISTERED.items():
            assert out.get(name, owner) == owner, "蓝图 %s 既被声明、又登记为 setup 例外" % name
            out[name] = owner
        _CACHE["bp_owner"] = out
    return _CACHE["bp_owner"]


def rule_owner(row):
    """一条规则属于哪个插件：蓝图路由看 endpoint 的蓝图前缀；@app.route 的手写路由不属于
    任何插件（None）。蓝图名对不上任何声明就抛错——归属映射不全时下面的减法是错的。"""
    ep = row["endpoint"]
    bp = ep.partition(".")[0] if "." in ep else None
    if bp is None:
        return None
    owner = blueprint_owners().get(bp)
    if owner is None:
        raise AssertionError("蓝图 %s 不在任何插件的声明里（规则 %s）——蓝图归属映射不全" % (bp, row["rule"]))
    return owner


def expected_without(domain, role):
    """移走 ``src/<domain>/`` 之后 role 进程应有的样子，只从声明推。

    级联规则与 registry._safe_ordered / mount_all 同一套，但独立实现：被移走域的插件
    整个消失、不记错；同进程里依赖「已不在的插件」的插件被跳过，每个记错一条、点名
    缺的依赖；依赖其它进程的插件不算缺失。``domain=None`` = 不移走任何域（全集）。"""
    ps = [p for p in declarations() if p.capability_domain() != domain]
    by = {p.name: p for p in ps if p.process in (role, "both")}
    other = {p.name for p in ps if p.process not in (role, "both")}
    errors, changed = [], True
    while changed:
        changed = False
        for name in sorted(by):
            missing = tuple(d for d in by[name].requires if d not in by and d not in other)
            if missing:
                errors.append((name, missing))
                del by[name]
                changed = True
    kept = [by[n] for n in by]
    caps, owners = set(), {}
    for p in kept:
        for m in p.provides:
            k = "%s/%s" % (p.capability_domain(), m)
            caps.add(k)
            owners[k] = p.name
    return {
        "plugins": {p.name for p in kept},
        "caps": caps,
        "owners": owners,
        "blueprints": [bp.name for p in kept for bp in p.all_blueprints()],
        "first_of": {p.name: next((bp.name for bp in p.all_blueprints()), None) for p in kept},
        "errors": sorted(errors),
    }


def combos():
    """全部组合：每个域 × 每个角色（域的清单从声明来，不手写）。"""
    if "combos" not in _CACHE:
        _CACHE["combos"] = [(d, r) for d in domains() for r in OFFLOAD]
    return _CACHE["combos"]


def pytest_generate_tests(metafunc):
    """收集期把「域 × 角色」参数化出去。"""
    if {"domain", "role"} <= set(metafunc.fixturenames):
        cs = combos()
        metafunc.parametrize("domain,role", cs, ids=["%s-%s" % c for c in cs])


def _kinds(bad):
    return {k for k, _ in bad}


def _fmt(bad):
    return "\n".join("[%s] %s" % b for b in bad)


# ---------------------------------------------------------------------
# 比对（纯函数；变异用例直接拿它们验红）
# ---------------------------------------------------------------------

def check_d1(res, domain, role):
    """入口不崩溃。登记的例外必须崩在登记写明的那一处；不崩了 = 登记过期。"""
    crashed = bool(res.get("crashed")) or bool(res.get("aborted")) or res.get("_returncode", 0) != 0
    known = KNOWN_D1_CRASH.get((domain, role))
    what = "移走 src/%s/ 后 %s 的入口" % (domain, role)
    if known is None:
        if crashed:
            return [("D1", "%s崩溃了：%s%s——未登记：其余的域本该照常起（拆 server.py 的验收判据，"
                           "或把这一处登记为已知不成立）"
                    % (what, res.get("crashed") or res.get("aborted"),
                       "" if res.get("crashed") else "（退出码 %s）" % res.get("_returncode")))]
        return []
    if not crashed:
        return [("D1", "登记过期：%s现在不崩了（KNOWN_D1_CRASH 里的这一条可以删了）" % what)]
    got = res.get("crashed") or []
    _why, exc, name = known
    if len(got) != 2 or got[0] != exc or name not in got[1]:
        return [("D1", "%s崩了，但不是登记的那一处（登记：%s 点名 %s；实际：%r）"
                       "——崩在别处 = 新的问题，另立一条登记" % (what, exc, name, got))]
    return []


def check_d2(res, exp):
    """已挂载插件、能力表与提供方、蓝图：恰好等于声明减去该域与级联。"""
    bad = []
    if not exp["plugins"] or not exp["caps"]:
        bad.append(("D2", "空转：推导出的期望是空的（插件 %d 个、能力 %d 项）——load_all 没有发现东西"
                    % (len(exp["plugins"]), len(exp["caps"]))))
    got = set(res.get("plugins") or [])
    if not got:
        bad.append(("D2", "空转：子进程报上来的已挂载插件是空的"))
    if got != exp["plugins"]:
        bad.append(("D2", "已挂载插件集合不符：缺 %s；多 %s"
                    % (sorted(exp["plugins"] - got), sorted(got - exp["plugins"]))))
    gotc = set(res.get("caps") or [])
    if gotc != exp["caps"]:
        bad.append(("D2", "能力表不符：缺 %s；多 %s"
                    % (sorted(exp["caps"] - gotc), sorted(gotc - exp["caps"]))))
    owners = res.get("owners") or {}
    for k in sorted(exp["caps"]):
        if k in gotc and owners.get(k) != exp["owners"][k]:
            bad.append(("D2", "能力 %s 的提供方不符：声明是 %s，实际是 %s"
                        % (k, exp["owners"][k], owners.get(k))))
    return bad + [("D2", t) for _k, t in check_blueprints(res, exp)]


_ERROR_LINE = re.compile(r"^\[plugin\] 加载 (\S+) 失败: (\w+): (.*)$", re.S)
_MISSING = re.compile(r"^插件 (\S+) 依赖缺失（已跳过）: (.+)$")
_MOUNT_FAILED = re.compile(r"^插件 (\S+) 依赖的插件挂载失败（已跳过）: (.+)$")


def parse_errors(lines):
    """load_errors 的每一行 → (名字, 类别, 缺的依赖)。类别：missing（声明推导得出的那种）/
    mount-failed（挂载期级联）/ other（别的错误）/ unparsed（格式都不认）。
    后三类原样报出来，不静默丢弃——它们都是声明推导里没有的错。"""
    out = []
    for line in lines:
        m = _ERROR_LINE.match(line)
        if not m:
            out.append((line, "unparsed", None))
            continue
        where, _exc, msg = m.groups()
        m2 = _MISSING.match(msg)
        if m2:
            out.append((m2.group(1), "missing", tuple(m2.group(2).split(", "))))
            continue
        m2 = _MOUNT_FAILED.match(msg)
        if m2:
            out.append((m2.group(1), "mount-failed", tuple(m2.group(2).split(", "))))
            continue
        out.append((where, "other", (_exc, msg)))     # 别的错误：带上异常类型，报文才有线索
    return out


def check_d3(res, exp, removed):
    """load_errors 恰好每个被级联的插件一条、点名缺的依赖；被移走的域自己不记错。"""
    got = parse_errors(res.get("load_errors") or [])
    bad = []
    want = sorted(exp["errors"])
    have = sorted((n, d) for n, kind, d in got if kind == "missing")
    if have != want:
        bad.append(("D3", "「依赖缺失」的记录不符：期望 %s；实际 %s" % (want, have)))
    for n, kind, d in got:
        if n in removed:
            bad.append(("D3", "被移走的域自己记了加载错误：%r——registry 对「目录不在」保持静默是"
                             "拍板过的（设计稿第七节 3），记了就是行为变了" % ((n, kind, d),)))
        elif kind == "unparsed":
            bad.append(("D3", "load_errors 里有格式不认的一行：%r" % n))
        elif kind == "other":
            bad.append(("D3", "声明推导里没有的加载错误（%s / %s）：插件 %s：%s" % (kind, d[0], n, d[1])))
        elif kind != "missing":
            bad.append(("D3", "声明推导里没有的加载错误（%s）：插件 %s：%s" % (kind, n, d)))
    return bad


def row_key(r):
    return (r["rule"], tuple(r["methods"]), r["endpoint"], r["handler"])


def check_d4(res, base_rows, gone):
    """规则集合（规则, 方法集, endpoint, 处理函数名）恰好等于基线减去被移走插件与级联插件的。"""
    want = {row_key(r) for r in base_rows if rule_owner(r) not in gone}
    got = {row_key(r) for r in res.get("url_map") or []}
    if not want:
        return [("D4", "空转：基线减完之后一条规则都不剩——gone=%s 把所有插件都划走了" % sorted(gone))]
    if want != got:
        miss, more = sorted(want - got), sorted(got - want)
        return [("D4", "规则集合不符：期望有、实际没有 %s%s；实际有、期望没有 %s%s"
                % (miss[:6], " …共 %d 条" % len(miss) if len(miss) > 6 else "",
                   more[:6], " …共 %d 条" % len(more) if len(more) > 6 else ""))]
    return []


def _kept_rule_for(kept_rows, path):
    """被移走的接口 path，在保留下来的规则里还有没有规则接得住。返回接住它的那条保留
    规则，或 None（= 没人接 → Flask 自己的 404）。

    谁接住由 Flask 自己的路由匹配机制回答（werkzeug 的 Map，规则串原样喂进去）——
    不自己写前缀比对：主进程上除根级通配 ``/<path:fn>``（入口页与静态文件的兜底）外
    还有带后缀的 ``/<path:_p>.map``（sourcemap），按前缀比会把接不住的也算成嫌疑。
    被移走的接口不是「没人接」，多半是落到了 ``/<path:fn>`` 上。"""
    rules = [Rule(r["rule"], methods=list(r["methods"]) or ["GET"], endpoint=r["endpoint"])
             for r in kept_rows]
    try:
        hit, _args = Map(rules).bind("fc-degrade").match(path, method="GET", return_rule=True)
    except NotFound:
        return None
    except MethodNotAllowed:
        raise AssertionError("被移走的接口 %s 只有别的 method 的保留规则接得住——D5 对这个形态没有期望" % path)
    for r in kept_rows:
        if r["rule"] == hit.rule and r["endpoint"] == hit.endpoint:
            return r
    raise AssertionError("werkzeug 匹配到了规则表里没有的规则：%r" % hit.rule)


def _cover_kind(kept):
    """接住被移走接口的保留规则属于哪一类：redirect（主进程重定向到 worker → 307）/
    fallback（根级兜底 → 答得和一条不存在的路径一样）。别的形态没有期望，抛错。"""
    ep = kept["endpoint"]
    if ep == "claude_worker_relay" or ep.startswith("claude_relay_"):
        return "redirect"
    if re.fullmatch(r"/<path:\w+>", kept["rule"]):
        return "fallback"
    raise AssertionError("被移走的接口落到了保留规则 %s（%s）上——它既不是主进程的重定向、也不是根级"
                         "兜底，D5 对这个形态没有期望" % (kept["rule"], ep))


# 一条从来不存在的路径：域都在时也没有任何规则认它。它落在根级兜底 ``/<path:fn>`` 上——
# 「被移走的接口 404」的准确含义是「答得和一条不存在的路径一样」，这条对照就是那个「一样」
SENTINEL = "/api/fc-no-such-endpoint/degrade-sentinel"


def check_d5(res, domain, role, base_rows, base_probes, gone, registered):
    """被移走插件的接口 404（被重定向通配接住时 307）；其余只读接口与基线一致；
    登记的已知例外必须仍是登记的样子，登记里的接口必须仍在探活。"""
    if not base_probes:
        return [("D5", "空转：%s 的探活基线是空的——D5 没有东西可比" % role)]
    bad, seen = [], set()
    probes = res.get("probes") or {}
    if probes.get(SENTINEL) != 404:
        bad.append(("D5", "对照不成立：%s 上一条从来不存在的路径 %s → %r（应为 404）——下面「被移走的接口 404」"
                          "的含义是「答得和一条不存在的路径一样」，这个前提不在就没法比"
                    % (role, SENTINEL, probes.get(SENTINEL, "<没探>"))))
    kept_rows = [r for r in base_rows if rule_owner(r) not in gone]
    for path in sorted(base_probes):
        base, got = base_probes[path], probes.get(path, "<没探>")
        owner = _probe_owner(base_rows, path)
        what = "%s GET %s" % (role, path)
        if owner in gone:
            kept = _kept_rule_for(kept_rows, path)
            want = 307 if kept is not None and _cover_kind(kept) == "redirect" else 404
            if got != want:
                bad.append(("D5", "%s → %r（被移走的插件 %s 的接口，期望 %s）" % (what, got, owner, want)))
        elif path in registered:
            seen.add(path)
            if got != 500:
                bad.append(("D5", "登记过期：%s → %r（登记的已知例外是 500：%s）——原因已经不在了，"
                                  "把 KNOWN_D5_500 里的这一条删掉" % (what, got, registered[path])))
        elif got != base:
            bad.append(("D5", "%s → %r（基线 %r）：src/%s/ 不在时这条保留的接口变了——它对被移走的域"
                              "有没声明的依赖" % (what, got, base, domain)))
    stale = sorted(set(registered) - seen)
    if stale:
        bad.append(("D5", "登记过期：%s 登记为已知例外，但不在 %s 的探活清单里" % (stale, role)))
    return bad


def _probe_owner(base_rows, path):
    """一条被探活的路径属于哪个插件：rule == path 且方法含 GET 的行。多行归属不一致就抛错。"""
    owners = set()
    for r in base_rows:
        if r["rule"] == path and "GET" in r["methods"]:
            owners.add(rule_owner(r))
    if len(owners) != 1:
        raise AssertionError("接口 %s 的归属不清（%s）——D5 的期望推不出来" % (
            path, sorted(str(o) for o in owners)))
    return owners.pop()


# ---------------------------------------------------------------------
# D6：目标域不在时，依赖点的行为等于登记的降级预期
# ---------------------------------------------------------------------
# 判别名登记在 role_behavior.REG 每条的 lack 里；观察值由 role_triggers.CALLERS 报上来。
# 每个判别都守一条：**没报的字段不能读成「恰好等于降级值」**（None / 空 / 空列表都是
# 「键缺失时 dict.get 的默认值」会冒充的东西）。

_ABSENT = object()      # 「没报这个键」——与 None / "" / [] 区分开
_TOKEN = TRIG.LACK_TOKEN
_SENTINEL_DIR = TRIG.sentinel_value("src.harness.consts", "_UPLOAD_DIR")


def _is_none(o, key):
    return key in o and o[key] is None


def _j_returns_none(o, ctx):
    return [] if _is_none(o, "ret") else ["应当返回 None，实际 %r" % (o.get("ret", "<没报>"),)]


def _j_env_untouched(o, ctx):
    if o.get("ret") == {"FC_LACK_PROBE": "1"} and _is_none(o, "token"):
        return []
    return ["应当原样返回传入的环境、不登记令牌，实际 env=%r 令牌=%r" % (o.get("ret", "<没报>"), o.get("token", "<没报>"))]


def _j_token_kept(o, ctx):
    return [] if o.get("token") == _TOKEN else ["令牌字段应当原样留着，实际 %r" % (o.get("token", "<没报>"),)]


def _j_empty_string(o, ctx):
    bad = []
    if "ret" not in o or o["ret"] != "":
        bad.append("函数应当返回空串，实际 %r" % (o.get("ret", "<没报>"),))
    if "const" not in o or o["const"] != "":
        bad.append("模块顶层常量 BILI_RUNTIME 应当是空串，实际 %r" % (o.get("const", "<没报>"),))
    return bad


def _j_system_node_fallback(o, ctx):
    r = o.get("ret")
    if (isinstance(r, list) and len(r) == 3 and r[0] is None and r[1] is None
            and isinstance(r[2], str) and "未找到 node" in r[2]):
        return []
    return ["应当跳过内置运行时、走系统 node 兜底（node 被屏蔽 → 三个值里前两个 None、报「未找到 node」），实际 %r" % (r,)]


def _j_returns_empty_list(o, ctx):
    return [] if o.get("ret", _ABSENT) == [] else ["应当返回空列表，实际 %r" % (o.get("ret", "<没报>"),)]


def _j_upload_ok(o, ctx):
    bad = []
    if o.get("status") != 200 or o.get("ok") is not True:
        bad.append("上传应当照常成功，实际 status=%r ok=%r" % (o.get("status"), o.get("ok")))
    if o.get("inside") is not True:
        bad.append("上传落点应当在沙箱内，实际 inside=%r" % (o.get("inside"),))
    return bad


def _j_state_dir_fallback(o, ctx):
    """降级分支用的是底座常量 st.STATE_DIR（调用器原样报上来）。注意它不是子进程自报的
    ``state_dir``——那个是环境变量 FC_STATE_DIR，比它少一层 data。"""
    r, sd = o.get("ret"), o.get("state_dir")
    if not isinstance(r, str):
        return ["应当返回一个路径，实际 %r" % (r,)]
    if not isinstance(sd, str) or not _inside(TEMP_ROOT, sd):
        return ["调用器没有报一个在沙箱内的 STATE_DIR：%r" % (sd,)]
    want = os.path.join(sd, "harness_uploads")
    same = os.path.normcase(os.path.realpath(r)) == os.path.normcase(os.path.realpath(want))
    return [] if same else ["应当自己拼出 STATE_DIR/harness_uploads（%s），实际 %r" % (want, r)]


def _j_migrate_rebind_lack(o, ctx):
    """真实调用（ctx 带依赖点 key）：**被挪走域的那条补绑**不得发生（模块不在，逐条
    try 跳过），其余域还在的补绑照常发生，迁移成功——先复制后切换的主链不受影响。
    LACK_BAD 自检（ctx 无 key）退化成「任何补绑发生都算坏」。"""
    target = ((ctx.get("key") or ("", "", ""))[2] if ctx else "")
    rebind = o.get("rebind") or []
    bad = []
    if o.get("code") != 200 or o.get("ok") is not True:
        bad.append("迁移应当照常成功（补绑是逐条 try 跳过的，不该打断主链），实际 code=%r ok=%r"
                   % (o.get("code"), o.get("ok")))
    if target:
        hit = [r for r in rebind if r.startswith(target + ".")]
        if hit:
            bad.append("目标域 %s 已被挪走，它的补绑不应发生，实际 %r" % (target, hit))
        # 登记文案的另一半：其余域还在的补绑必须照常发生——rebind 若一个非目标域
        # 条目都没有，说明补绑批整体没跑（也被坏样本挡住）却只有 7 条里的 0 条，红
        others = [r for r in rebind if not r.startswith(target + ".")]
        if not others:
            bad.append("其余域的补绑一条都没发生（rebind=%r）——补绑批整体未生效" % (rebind,))
    elif rebind:
        bad.append("不应有任何补绑发生，实际 %r" % (rebind,))
    return bad


def _j_says_refresh_failed(o, ctx):
    msgs = o.get("msgs")
    if (isinstance(msgs, list) and len(msgs) == 1 and isinstance(msgs[0], str)
            and "刷新失败" in msgs[0] and "No module named" in msgs[0]):
        return []
    return ["应当恰好说一句「压缩引擎检测刷新失败（…No module named…）」，实际 %r" % (msgs,)]


def _j_panel_hook_off(o, ctx):
    """文档监视的钩子在 doc 不在时：类型集合为空、打开入口是 None、监视整块关闭
    （不建打开线程、不排队）——喂了三种事件也纹丝不动。"""
    bad = []
    if o.get("exts") != [] or o.get("images") != []:
        bad.append("类型集合应当为空，实际 %r / %r" % (o.get("exts", "<没报>"), o.get("images", "<没报>")))
    if o.get("opener") is not False:
        bad.append("打开入口应当是 None，实际 %r" % (o.get("opener", "<没报>"),))
    if o.get("enabled") is not False or o.get("queued") != 0 or o.get("thread") is not False:
        bad.append("监视应当整块关闭（不建打开线程、不排队），实际 %r"
                   % {k: o.get(k, "<没报>") for k in ("enabled", "queued", "thread")})
    return bad


LACK_JUDGES = collections.OrderedDict((
    ("returns_none", _j_returns_none),
    ("env_untouched", _j_env_untouched),
    ("token_kept", _j_token_kept),
    ("empty_string", _j_empty_string),
    ("system_node_fallback", _j_system_node_fallback),
    ("returns_empty_list", _j_returns_empty_list),
    ("upload_ok", _j_upload_ok),
    ("state_dir_fallback", _j_state_dir_fallback),
    ("says_refresh_failed", _j_says_refresh_failed),
    ("panel_hook_off", _j_panel_hook_off),
    ("migrate_rebind", _j_migrate_rebind_lack),
))

# 每个判别名对应「已知该报的坏样本」——都是差一点的那一种（见 test_d6_judges_go_red）
LACK_BAD = collections.OrderedDict((
    ("returns_none", [{"ret": "module"}, {"ret": {}}, {}]),
    ("env_untouched", [{"ret": {"FC_LACK_PROBE": "1", "FC_DOC_ENV": "x"}, "token": None},
                       {"ret": {"FC_LACK_PROBE": "1"}, "token": "tok"},
                       {"ret": {"FC_LACK_PROBE": "1"}}]),
    ("token_kept", [{"token": None}, {}]),
    ("empty_string", [{"ret": "", "const": r"C:\bili"}, {"ret": r"C:\bili", "const": ""}, {"ret": ""}]),
    ("system_node_fallback", [{"ret": [r"C:\bili\node.exe", "x.js", None]},
                              {"ret": [None, None, None]},
                              {"ret": [None, None, "billion-context 不可用（node 18 过旧）"]}]),
    ("returns_empty_list", [{"ret": [r"D:\probe"]}, {}]),
    ("upload_ok", [{"status": 500, "ok": False, "inside": False},
                   {"status": 200, "ok": True, "inside": False},
                   {"status": 200, "ok": True}]),
    ("state_dir_fallback", [{"ret": r"C:\elsewhere\harness_uploads"},
                            {"ret": r"D:\sb\other"}]),
    ("says_refresh_failed", [{"msgs": []}, {"msgs": ["· 压缩引擎检测已刷新（无需重启工具）"]},
                             {"msgs": ["· 刷新失败", "· 又一句"]}]),
    ("panel_hook_off", [{"exts": [], "images": [], "opener": True},            # 入口还能调：doc 明明在
                        {"exts": ["pptx"], "images": [], "opener": False},    # 还拿到了类型
                        {"exts": [], "images": ["png"], "opener": False},     # 只漏了图片那一组
                        {"exts": [], "images": [], "opener": False,
                         "enabled": True, "queued": 0, "thread": False},      # 监视没关
                        {"exts": [], "images": [], "opener": False,
                         "enabled": False, "queued": 1, "thread": True},      # 关了却排了队
                        {"exts": [], "images": [], "opener": False}]),        # 没报监视的状态
    ("migrate_rebind", [{"code": 500, "ok": False, "rebind": []},              # 迁移没成功：主链被打断
                        {"code": 200, "ok": True,
                         "rebind": ["src.harness.meta._META_FILE"]}]),        # 域不在却有补绑
))

# 「域都在时降级预期也成立」的依赖点：{(文件, 函数): 为什么}。D6 的反向自检要把同一批调用放到
# 域都在的进程里跑一遍，降级预期必须不成立；这三处例外的原因是沙箱里本来就没有那个东西 /
# 调用器在对照里做了与降级同款的截断 / 降级预期本来就是「行为不变」。原因不在了（沙箱里
# 装上了内置运行时）这里会红，由人重新判。
HOLDS_WHEN_PRESENT = {
    ("net/proxy.py", "_detect_bili_cmd"): "沙箱副本里没有内置 bili 运行时：域都在时走的也是系统 node 兜底",
    ("harness/claude_default.py", "_register_codegraph_mcp"):
        "对照里把 _cg_argv 截断成「未装」（不让测试注册 MCP、写 claude 配置）：与降级同款返回空列表",
    ("harness/routes.py", "harness_upload"): "降级预期本来就是「上传照常成功」，与域在不在无关",
}


def site_keys():
    """第 3 层登记表里的依赖点，按 (文件, 函数) 去重——D6 的调用器必须恰好覆盖它（双向）。"""
    if "site_keys" not in _CACHE:
        keys = {(rel, func) for rel, func, _target in RUN.behavior().REG}
        callers = set(TRIG.CALLERS)
        assert keys == callers, "第 3 层登记表的依赖点与 D6 的调用器对不上：没有调用器的 %s；登记表里没有的 %s" % (
            sorted(keys - callers), sorted(callers - keys))
        assert keys, "空转：第 3 层登记表是空的"
        _CACHE["site_keys"] = keys
    return _CACHE["site_keys"]


def d6_items(domain, role):
    """D6 的清单：登记表里目标域是 ``domain`` 的依赖点（None = 不过滤），在 role 进程里会跑、
    且移走 domain 之后调用点所在的域还在。条目带登记的降级判别名。"""
    beh = RUN.behavior()
    _sites, procs, _consumers = beh.scan_all()
    kept = {p.capability_domain() for p in declarations()
            if p.name in expected_without(domain, role)["plugins"]}
    items = []
    for (rel, func, target), entry in beh.REG.items():
        if domain is not None and target.split(".")[1] != domain:
            continue
        if rel.split("/")[0] not in kept:
            continue              # 调用点跟着那个域一起没了：这个点已经不存在
        if role not in procs.get((rel, func), set()):
            continue              # 这一点不在这个进程里跑
        lack = entry.get("lack") or {}
        assert lack.get("judge") in LACK_JUDGES, (
            "第 3 层登记表里 src/%s 的 %s() → %s 没写 lack.judge，或判别名 %r 不存在"
            % (rel, func, target, lack.get("judge")))
        items.append({"file": rel, "func": func, "target": target, "judge": lack["judge"]})
    return items


def check_d6(report, items, ctx):
    """清单里的每个依赖点：子进程报了、调用没抛、观察值满足登记的降级判别。"""
    if not items:
        return [("D6", "空转：这个组合没有可验的依赖点")]
    bad = []
    for it in items:
        where = "src/%s 的 %s()（→ %s）" % (it["file"], it["func"], it["target"])
        r = (report or {}).get("%s::%s" % (it["file"], it["func"]))
        if r is None:
            bad.append(("D6", "%s：子进程没有报降级观察" % where))
        elif r.get("raised"):
            bad.append(("D6", "%s：目标域不在时抛了：%s——没有降级" % (where, r["raised"])))
        else:
            # 判别要按依赖点的目标域分条判（迁移补绑：被挪走域的那条不发生、其余照常）
            ictx = dict(ctx, key=(it["file"], it["func"], it["target"]))
            bad += [("D6", "%s：%s" % (where, t))
                    for t in LACK_JUDGES[it["judge"]](r.get("obs") or {}, ictx)]
    return bad


def check_structure(res, domain, role, base):
    """D1~D4：入口、插件 / 能力 / 蓝图、加载错误、规则集合。不需要哨兵对照，所以没有
    探哨兵的报告（会话级的基线、声明变异的子进程）也能拿来比。"""
    bad = check_d1(res, domain, role)
    if res.get("crashed") or res.get("aborted") or res.get("_returncode", 0) != 0:
        return bad             # 入口没走完：后面的事实不存在，不出结论（D1 已报或已登记）
    exp = expected_without(domain, role)
    gone = gone_plugins(domain, role)
    return (bad + check_d2(res, exp) + check_d3(res, exp, plugins_of(domain, role))
            + check_d4(res, base["url_map"], gone))


def gone_plugins(domain, role):
    """移走 domain 之后 role 进程里应当消失的插件：该域的 + 被级联的。"""
    return plugins_of(domain, role) | {n for n, _ in expected_without(domain, role)["errors"]}


def check_degrade(res, domain, role, base):
    """移走 domain 后 role 的报告，对照声明推导的期望（D1~D6）。返回 [(不变式, 说明)]，
    空 = 全部成立。入口没走完的组合只出 D1 的结论（后面的事实不存在）。"""
    bad = check_structure(res, domain, role, base)
    if res.get("crashed") or res.get("aborted") or res.get("_returncode", 0) != 0:
        return bad
    # D6 只对移域组合有意义（domain=None = 不移走任何域，谈不上「目标域不在时的降级」；
    # 域都在时的对照由 test_d6_holds_only_when_the_domain_is_missing 专门做）。清单为空的
    # 组合（term 不是任何依赖点的目标）没有 D6 可言；「一条都没有」是空转，由
    # test_d6_judges_go_red 的 seen == site_keys() 管
    items = d6_items(domain, role) if domain is not None else []
    d6 = check_d6((res.get("behavior") or {}).get("d6"), items, d6_ctx(res)) if items else []
    return (bad + check_d5(res, domain, role, base["url_map"], base["probes"], gone_plugins(domain, role),
                           KNOWN_D5_500.get((domain, role), {}))
            + d6)


# ---------------------------------------------------------------------
# 沙箱与子进程
# ---------------------------------------------------------------------

@pytest.fixture(scope="module")
def sandbox(role_workdir):
    """共用的沙箱副本。skills / web / ico 不是被测对象，但入口要用：W5 的同步读 skills，
    入口页与 favicon 按 app_state.WEB_DIR 定位——副本里没有的话 ``/`` 与 ``/favicon.ico``
    的失败就不是「移走了一个域」造成的（第一轮取数踩过这个假象）。"""
    sb = role_workdir / "degrade-sandbox"
    for d in SANDBOX_DIRS:
        shutil.copytree(os.path.join(ROOT, d), str(sb / d), ignore=IGNORE)
    assert _inside(TEMP_ROOT, str(sb)), sb
    return sb


@contextlib.contextmanager
def removed(sb, domain):
    """把沙箱副本里的 src/<域>/ 挪走（改名到 .moved/，不删除），用完挪回。"""
    import src.app_state as st

    src, dst = sb / "src" / domain, sb / ".moved" / domain
    assert src.is_dir(), "沙箱副本里没有 src/%s/：%s" % (domain, src)
    assert not dst.exists(), "上一个组合的域没有挪回来：%s" % dst
    dst.parent.mkdir(exist_ok=True)
    st.replace_retry(str(src), str(dst), op=os.rename, budget=st.REPLACE_WAIT)
    try:
        yield
    finally:
        try:
            st.replace_retry(str(dst), str(src), op=os.rename, budget=st.REPLACE_WAIT)
        except BaseException:
            # 没挪回来：副本里这一个域就不在了，之后的用例跑的是「域被移走」的代码——
            # 记下来，run(src_root=…) 一见这份副本就拒绝出结论
            RUN.POISONED.add(os.path.normcase(os.path.abspath(str(src))))
            raise


@pytest.fixture(scope="module")
def degraded(sandbox, role_results):
    """get(域, 角色) → 移走该域后那个角色的子进程报告（模块级缓存：每个组合只起一次）。
    基线（域都在时的报告）是会话级的 role_results——同一个启动器、同一套探活清单。"""
    cache = {}

    def get(domain, role):
        key = (domain, role)
        if key not in cache:
            with removed(sandbox, domain):
                # 探活清单多带一条从来不存在的路径：它是「兜底对不存在的路径答什么」的
                # 对照（见 SENTINEL）；行为阶段走 D6 的清单（目标域不在时的降级）
                cache[key] = RUN.run(role, sandbox.parent, src_root=sandbox,
                                     tag="-degrade-%s" % domain,
                                     probes=RUN.probe_list(role) + [SENTINEL],
                                     behavior={"d6": d6_items(domain, role)}, w5=False)
        return cache[key]
    return get


def _precheck(res, crashed_ok):
    """出结论之前的前提：隔离自报通过；两道闸门都在位、都没拦到东西。入口崩溃的组合
    没有第二次闸门自检，只认装好后的那一次。网络那道与外部命令那道对称：崩溃发生在
    入口导入期，此前已导入的模块若想联网，闸门会拦下、记进 net_blocked——这里不读它，
    「拦到了必须红」的保证就在这一组合缺位（2026-12-04 对抗审计）。"""
    bad = RUN.check_self_report(res)
    assert bad == [], "隔离自报不通过，整组不出结论：%s\n--- stderr 尾部 ---\n%s" % (
        "；".join(bad), res["_stderr_tail"])
    st = res.get("gate_selftest") or {}
    assert st.get("before") == [], "外部命令闸门自检不通过，blocked 清单不可信：%r" % (st,)
    assert res.get("blocked") == [], "子进程想拉起外部命令（已被拦下、没有真跑）：%s" % (res.get("blocked"),)
    assert res.get("net_blocked") == [], "子进程想联网（已被拦下、没有真连）：%s" % (res.get("net_blocked"),)
    if not crashed_ok:
        RUN.gate(res)


def _pick(pred, what):
    """按谓词从声明推导里挑第一个组合；一个都没有就是空转。"""
    for domain, role in combos():
        if pred(domain, role):
            return domain, role
    raise AssertionError("空转：找不到「%s」的组合" % what)


# =====================================================================
# 不变式
# =====================================================================

@pytest.fixture()
def base(role_results):
    """基线：域都在时三个角色的报告（会话级，见 conftest.py 的 role_results）。"""
    return role_results


def test_removing_a_domain_leaves_the_rest_standing(degraded, base, domain, role):
    """D1~D5：每个域 × 两个角色（参数化见 pytest_generate_tests）。"""
    res = degraded(domain, role)
    _precheck(res, crashed_ok=(domain, role) in KNOWN_D1_CRASH)
    bad = check_degrade(res, domain, role, base[role])
    assert bad == [], _fmt(bad)


def has_plugins_in(domain, role):
    """这个域在 role 进程里有没有插件（doc 是主进程侧的：worker 里没有，移走它对 worker 无影响）。"""
    return bool(plugins_of(domain, role))


def plugin_has_routes(name):
    """一个插件有没有蓝图：声明的，或它的 setup 里注册的例外（口径与 D4 的归属映射一致）。"""
    if any(bp for p in declarations() if p.name == name for bp in p.all_blueprints()):
        return True
    return name in set(RUN.SETUP_REGISTERED.values())


def has_routes_in(domain, role):
    """移走这个域之后，role 进程里该消失的插件（这个角色里的该域插件 + 被级联的）里
    有没有带蓝图的——有，D4 才有规则可比。term 是纯能力插件、没有 HTTP 面：在主进程里
    移走它不少规则；eventlog 自己也没有蓝图，但移走它会级联掉 worker 里的 harness 一族；
    doc / editor / res / sys / vcs 是主进程侧的，worker 里移走它们无影响。"""
    return any(plugin_has_routes(n) for n in gone_plugins(domain, role))


def test_the_expectations_are_not_vacuous(base):
    """空转自检：每个不变式都真的有东西可比。"""
    casc = [(d, r) for d, r in combos() if expected_without(d, r)["errors"]]
    assert casc, "空转：没有任何组合会产生级联——D3 的「恰好每个被级联的插件一条」是空话"
    quiet = [(d, r) for d, r in combos()
             if not expected_without(d, r)["errors"] and has_plugins_in(d, r)]
    assert quiet, "空转：找不到「只少自己、没有级联」的组合"
    for d, r in combos():
        exp = expected_without(d, r)
        assert not (plugins_of(d, r) & exp["plugins"]), (d, r)              # 被移走的插件不在期望里
        assert not ({n for n, _ in exp["errors"]} & exp["plugins"]), (d, r)   # 被级联的也不在
    # 两组对照：该消失的插件里有带蓝图的，移走后必须有规则被划走（D4 有东西可比）；
    # 都没有蓝图的，一条都不能少（gone 没有划走别人的规则）
    with_, without = [], []
    for d, r in combos():
        lost = [x for x in base[r]["url_map"] if rule_owner(x) in gone_plugins(d, r)]
        (with_ if has_routes_in(d, r) else without).append(((d, r), lost))
    assert with_ and without, (len(with_), len(without))
    assert all(lost for _k, lost in with_), (
        "空转：该消失的插件里有带蓝图的，移走后却一条规则都没少（D4 是空话）：%s"
        % [k for k, lost in with_ if not lost])
    assert not any(lost for _k, lost in without), (
        "该消失的插件都没有蓝图，规则却被划走了：%s"
        % [(k, lost[:3]) for k, lost in without if lost])
    # 登记的每一条都对应真实的组合 / 探活清单里的接口
    for d, r in KNOWN_D1_CRASH:
        assert (d, r) in combos(), (d, r)
    for (d, r), items in KNOWN_D5_500.items():
        assert (d, r) in combos() and items, (d, r)
        for p in items:
            assert p in RUN.probe_list(r), "登记的接口 %s 不在 %s 的探活清单里" % (p, r)
    # 对照：不移走任何域的期望 == 第 1 层的期望（同一份声明的两种读法必须一致）
    for r in OFFLOAD:
        exp = expected_without(None, r)
        want = _SMOKE.expected(r)
        assert exp["plugins"] == want["plugins"] and exp["caps"] == want["caps"], r
        assert exp["errors"] == [] and exp["blueprints"] == want["blueprints"], r


# =====================================================================
# 反向自检：每一类都要有一个已知该报的坏样本证明它会报
# =====================================================================

def _cascaded():
    """一个「移走它会让同进程里另一个插件被级联」的组合。"""
    return _pick(lambda d, r: bool(expected_without(d, r)["errors"]), "有级联")


def _quiet():
    return _pick(lambda d, r: has_plugins_in(d, r) and not expected_without(d, r)["errors"], "没有级联")


def test_d1_goes_red(degraded, base):
    domain, role = _quiet()
    good = degraded(domain, role)
    assert check_degrade(good, domain, role, base[role]) == []        # 对照：原样不报
    r = copy.deepcopy(good)
    r["crashed"] = ["ImportError", "No module named 'src.nowhere'"]
    bad = check_degrade(r, domain, role, base[role])
    assert _kinds(bad) == {"D1"} and "未登记" in bad[0][1], _fmt(bad)
    r = copy.deepcopy(good)
    r["_returncode"] = 3                                           # 崩了但没记下异常
    assert _kinds(check_degrade(r, domain, role, base[role])) == {"D1"}
    # 批 3 拆完 server.py：KNOWN_D1_CRASH 清空（组装根导入期引用业务域的形态已消失）。
    # check_d1 的三个「登记」分支查的是模块级字典、不是入参——用合成登记直接驱动它，
    # 判别逻辑坏了仍然有人报（不能因为真实登记为空就不验）。
    _fake_d1 = {("nowhere", "main"): ("合成登记", "ModuleNotFoundError", "nowhere 域")}
    _real_d1 = globals()["KNOWN_D1_CRASH"]
    globals()["KNOWN_D1_CRASH"] = _fake_d1
    try:
        # check_d1 只读报告字典（crashed / _returncode）——手造最小现场，不真起子进程
        real = {"crashed": ["ModuleNotFoundError", "nowhere 域不存在"],
                "_returncode": 1}
        assert check_d1(real, "nowhere", "main") == []               # 对照：登记的那一条不报
        r = copy.deepcopy(real)
        r.pop("crashed", None)
        r["_returncode"] = 0
        bad = check_d1(r, "nowhere", "main")                          # 不崩了：登记过期
        assert _kinds(bad) == {"D1"} and "登记过期" in bad[0][1], _fmt(bad)
        r = copy.deepcopy(real)
        r["crashed"] = ["ModuleNotFoundError", "No module named 'src.somewhere_else'"]
        bad = check_d1(r, "nowhere", "main")                          # 崩在别处
        assert _kinds(bad) == {"D1"} and "不是登记的那一处" in bad[0][1], _fmt(bad)
    finally:
        globals()["KNOWN_D1_CRASH"] = _real_d1
    for (d, ro), (_why, exc, name) in KNOWN_D1_CRASH.items():
        real = degraded(d, ro)
        assert check_degrade(real, d, ro, base[ro]) == []            # 对照：登记的那一条不报
        r = copy.deepcopy(real)
        r.pop("crashed", None)
        r["_returncode"] = 0
        bad = check_d1(r, d, ro)                                     # 不崩了：登记过期
        assert _kinds(bad) == {"D1"} and "登记过期" in bad[0][1], _fmt(bad)
        r = copy.deepcopy(real)                                      # 崩在别处
        r["crashed"] = [exc, "No module named 'src.somewhere_else'"]
        bad = check_d1(r, d, ro)
        assert _kinds(bad) == {"D1"} and "不是登记的那一处" in bad[0][1], _fmt(bad)
        r = copy.deepcopy(real)                                      # 异常类型也变了
        r["crashed"] = ["RuntimeError", "No module named '%s'" % name]
        assert _kinds(check_d1(r, d, ro)) == {"D1"}


def test_d2_d3_go_red(degraded, base):
    domain, role = _cascaded()
    exp = expected_without(domain, role)
    good = degraded(domain, role)
    assert check_degrade(good, domain, role, base[role]) == []        # 对照
    victim, deps = exp["errors"][0]

    r = copy.deepcopy(good)
    r["plugins"].append(victim)                                    # 被级联的插件塞回来
    bad = check_degrade(r, domain, role, base[role])
    assert "D2" in _kinds(bad) and any(victim in t for _, t in bad), _fmt(bad)

    r = copy.deepcopy(good)
    r["plugins"].remove(sorted(exp["plugins"])[0])                  # 少一个保留的插件
    assert "D2" in _kinds(check_degrade(r, domain, role, base[role]))

    cap = sorted(exp["caps"])[0]
    r = copy.deepcopy(good)
    r["caps"].append("nowhere/nothing")                             # 多一项能力
    r2 = copy.deepcopy(good)
    r2["owners"][cap] = "someone-else"                              # 能力的提供方变了
    assert "D2" in _kinds(check_degrade(r, domain, role, base[role]))
    assert "D2" in _kinds(check_degrade(r2, domain, role, base[role]))

    r = copy.deepcopy(good)
    r["load_errors"] = []                                           # 级联的错没记
    bad = check_degrade(r, domain, role, base[role])
    assert "D3" in _kinds(bad) and any(victim in t for _, t in bad), _fmt(bad)

    r = copy.deepcopy(good)
    r["load_errors"] = ["[plugin] 加载 %s 失败: ValueError: 插件 %s 依赖缺失（已跳过）: nowhere"
                        % (victim, victim)]                         # 点名的依赖不对
    assert "D3" in _kinds(check_degrade(r, domain, role, base[role]))

    r = copy.deepcopy(good)
    r["load_errors"] = good["load_errors"] + [
        "[plugin] 加载 editor 失败: ValueError: 插件 editor 依赖缺失（已跳过）: nowhere"]
    bad = check_degrade(r, domain, role, base[role])
    assert "D3" in _kinds(bad) and any("nowhere" in t for _, t in bad), _fmt(bad)

    r = copy.deepcopy(good)
    kept = sorted(exp["plugins"])[0]
    r["load_errors"] = good["load_errors"] + [                     # 挂载期才失败的错（别的保留插件）
        "[plugin] 加载 %s 失败: ImportError: No module named 'src.nowhere'" % kept]
    bad = check_degrade(r, domain, role, base[role])
    assert "D3" in _kinds(bad) and any("声明推导里没有" in t and "ImportError" in t and kept in t
                                       for _, t in bad), _fmt(bad)

    r = copy.deepcopy(good)
    r["load_errors"] = good["load_errors"] + ["[plugin] 某某某"]     # 格式都不认
    assert "D3" in _kinds(check_degrade(r, domain, role, base[role]))

    one = sorted(plugins_of(domain, role))[0]
    r = copy.deepcopy(good)
    r["load_errors"] = good["load_errors"] + [
        "[plugin] 加载 %s 失败: ImportError: No module named 'src.nowhere'" % one]
    bad = check_degrade(r, domain, role, base[role])
    assert "D3" in _kinds(bad) and any("自己记了加载错误" in t for _, t in bad), _fmt(bad)


def test_d4_d5_go_red(degraded, base):
    domain, role = _cascaded()
    gone = gone_plugins(domain, role)
    good = degraded(domain, role)
    assert check_degrade(good, domain, role, base[role]) == []        # 对照

    exp_rows = [r for r in base[role]["url_map"] if rule_owner(r) not in gone]
    lost = [r for r in base[role]["url_map"] if rule_owner(r) in gone]
    assert lost and exp_rows, "空转：这个组合里没有「被移走的规则」或没有「保留的规则」"

    r = copy.deepcopy(good)
    r["url_map"].append(copy.deepcopy(lost[0]))                      # 被移走的规则还在
    bad = check_degrade(r, domain, role, base[role])
    assert "D4" in _kinds(bad) and any(lost[0]["rule"] in t for _, t in bad), _fmt(bad)

    r = copy.deepcopy(good)
    r["url_map"].remove(next(x for x in r["url_map"] if row_key(x) == row_key(exp_rows[0])))
    bad = check_degrade(r, domain, role, base[role])
    assert "D4" in _kinds(bad) and any(exp_rows[0]["rule"] in t for _, t in bad), _fmt(bad)

    # D5：保留的接口变了 / 被移走的接口还在 / 没探
    kept_p = next(p for p in sorted(base[role]["probes"]) if _probe_owner(base[role]["url_map"], p) not in gone)
    gone_p = [p for p in sorted(base[role]["probes"]) if _probe_owner(base[role]["url_map"], p) in gone]
    assert gone_p, "空转：这个组合里没有被探活的「被移走的接口」"
    r = copy.deepcopy(good)
    r["probes"][kept_p] = 500
    bad = check_degrade(r, domain, role, base[role])
    assert "D5" in _kinds(bad) and any(kept_p in t for _, t in bad), _fmt(bad)
    r = copy.deepcopy(good)
    r["probes"][gone_p[0]] = 200
    bad = check_degrade(r, domain, role, base[role])
    assert "D5" in _kinds(bad) and any(gone_p[0] in t for _, t in bad), _fmt(bad)
    r = copy.deepcopy(good)
    del r["probes"][kept_p]
    assert "D5" in _kinds(check_degrade(r, domain, role, base[role]))

    # （批 3 拆完 server.py 后 KNOWN_D5_500 为空：原「handler 函数体内 import 被移走
    # 域 → 500」的形态随路由下沉消失——路由跟域走、挪走即 404、不在探活清单。）
    # check_d5 的「登记」两个分支用合成样本验（registered 是入参，判别坏了仍有人报）：
    reg = copy.deepcopy(good)
    fake_reg = {kept_p: "合成登记：这条已知会 500"}
    # 对照：登记的那条照常 200（登记是「预期 500」，200 = 过期）——所以「不报」的
    # 对照不能拿 200 构造，改拿 500 构造「登记仍成立」：registered 的本义是
    # 「这条在域移走后会 500」，探到 500 就是登记的样子，不报
    r = copy.deepcopy(reg)
    r["probes"][kept_p] = 500
    assert check_d5(r, domain, role, base[role]["url_map"], base[role]["probes"],
                    gone_plugins(domain, role), fake_reg) == [], "对照：登记的样子（500）不报"
    # 不再 500（探到 200）：登记过期，必须红
    r = copy.deepcopy(reg)
    r["probes"][kept_p] = 200
    bad = check_d5(r, domain, role, base[role]["url_map"], base[role]["probes"],
                   gone_plugins(domain, role), fake_reg)
    assert any("登记过期" in tt and kept_p in tt for _, tt in bad), _fmt(bad)
    # 登记里塞一条早就不存在的接口（不在基线探活清单）→ 末尾 stale 分支必报
    r = copy.deepcopy(reg)
    fake = dict(fake_reg, **{"/api/nowhere": "早就不存在的接口"})
    bad = check_d5(r, domain, role, base[role]["url_map"], base[role]["probes"],
                   gone_plugins(domain, role), fake)
    assert any("登记过期" in tt and "/api/nowhere" in tt for _, tt in bad), _fmt(bad)

    # 未登记的组合冒出一条 500：必须红（新增的手写路由硬依赖）
    r = copy.deepcopy(good)
    r["probes"][kept_p] = 500
    assert "D5" in _kinds(check_degrade(r, domain, role, base[role]))


def test_d5_refuses_to_guess_on_an_unknown_shape(degraded, base):
    """被移走的接口落到保留规则上：只认两种给得出期望的——主进程的重定向（307）、根级
    兜底（答得和一条不存在的路径一样）。带别的转换器判不了的、别的形态的，一律抛错
    点名——不猜一个状态码。对照（哨兵）不成立时，D5 也不出「被移走的接口 404」的结论。"""
    def row(rule, ep="bp.fn"):
        return {"rule": rule, "methods": ["GET"], "endpoint": ep, "handler": "fn"}

    fn = row("/<path:fn>", "index")                     # 主进程真实就有的根级兜底
    relay = row("/api/harness/<path:sub>", "claude_worker_relay")
    smap = row("/<path:_p>.map", "sourcemap")           # 真实就有：带后缀的根级通配
    main_rules = {r["rule"] for r in base["main"]["url_map"]}
    assert {fn["rule"], smap["rule"]} <= main_rules, (
        "主进程上的根级通配变了（%s）——D5 的推导要跟着改" % sorted({fn["rule"], smap["rule"]} - main_rules))
    rows = [fn, relay, row("/api/harness", "claude_worker_relay"), smap,
            row("/api/files/<int:fid>"), row("/api/keep")]
    assert _kept_rule_for(rows, "/api/keep")["rule"] == "/api/keep"            # 静态相等优先于兜底
    assert _kept_rule_for(rows, "/api/harness/a/b")["rule"] == "/api/harness/<path:sub>"
    assert _kept_rule_for(rows, "/api/harness")["rule"] == "/api/harness"             # 重定向的精确端点
    assert _kept_rule_for(rows, "/api/nowhere")["rule"] == "/<path:fn>"        # 只剩兜底接
    assert _kept_rule_for(rows, "/api/doc/stat")["rule"] == "/<path:fn>"       # 带后缀的通配接不住它
    assert _kept_rule_for(rows, "/x.js.map")["rule"] == "/<path:_p>.map"
    assert _kept_rule_for([relay, row("/api/keep")], "/api/nowhere") is None   # 没人接
    assert _kept_rule_for(rows, "/api/files/7")["rule"] == "/api/files/<int:fid>"   # 别的转换器照样判得准
    assert _cover_kind(relay) == "redirect"
    assert _cover_kind(row("/api/claude/api_config", "claude_relay_x")) == "redirect"
    assert _cover_kind(fn) == "fallback"
    for unknown in (smap, row("/api/files/<path:name>", "files.get"), row("/api/doc/stat", "not_a_relay.fn")):
        with pytest.raises(AssertionError) as e:
            _cover_kind(unknown)
        assert "没有期望" in str(e.value), unknown

    domain, role = _quiet()
    good = degraded(domain, role)
    gone = gone_plugins(domain, role)

    def d5(r):
        return check_d5(r, domain, role, base[role]["url_map"], base[role]["probes"], gone, {})

    r = copy.deepcopy(good)
    r["probes"][SENTINEL] = 500                                           # 兜底对不存在的路径答了 500
    assert any("对照不成立" in t for _, t in d5(r)), _fmt(d5(r))
    r = copy.deepcopy(good)
    r["probes"].pop(SENTINEL)                                             # 根本没探对照
    assert any("对照不成立" in t for _, t in d5(r)), _fmt(d5(r))
    # 真实的被移走接口：确实是被根级兜底接住的（或没人接），状态码与哨兵一致
    kept_rows = [x for x in base[role]["url_map"] if rule_owner(x) not in gone]
    gone = gone_plugins(domain, role)
    moved = [p for p in sorted(base[role]["probes"])
             if p != SENTINEL and _probe_owner(base[role]["url_map"], p) in gone]
    assert moved, "空转：这个组合里没有被探活的「被移走的接口」"
    for p in moved:
        kept = _kept_rule_for(kept_rows, p)
        assert kept is None or _cover_kind(kept) == "fallback", (p, kept and kept["rule"])
        assert good["probes"][p] == good["probes"][SENTINEL] == 404, (p, good["probes"][p])


# ---- D6 的反向自检 -------------------------------------------------------------

def test_d6_judges_go_red(degraded, base):
    """每个降级判别都要有已知该报的坏样本（差一点的那一种、静默吞掉的那种、根本没报的
    那种）；拿不到观察值、调用抛了、清单空了，check_d6 也要报。对照：真实的降级观察
    全部通过，而且登记表里的每个依赖点都被某个移域组合真实验到过。"""
    assert set(LACK_BAD) == set(LACK_JUDGES), (sorted(set(LACK_JUDGES) - set(LACK_BAD)),
                                               sorted(set(LACK_BAD) - set(LACK_JUDGES)))
    ctx = {"state_dir": os.path.join(TEMP_ROOT, "fc-state")}
    for name, judge in LACK_JUDGES.items():
        for bad in LACK_BAD[name]:
            assert judge(bad, ctx) != [], (name, bad)             # 坏样本必须报
    # migrate_rebind 的「其余域补绑照常发生」分支只在带依赖点 key 的 ctx 里走到
    # （check_d6 传 key；上面的统一循环喂的 ctx 没有）——单独给带键坏样本。
    # 三条各管一段：前两条同时也会命中别的分支；只有第三条（迁移成功、目标域的
    # 补绑没发生、其余域也一条没有）是「其余域补绑照常发生」那半句独力报出来的
    # ——删掉那个分支，前两条照样红，只有第三条会漏
    _mk = [{"code": 200, "ok": True, "rebind": ["src.harness.consts._UPLOAD_DIR"]},  # 被挪走域的补绑发生了
           {"code": 400, "ok": False, "rebind": []},                                 # 迁移本身失败
           {"code": 200, "ok": True, "rebind": []}]                                  # 其余域的补绑一条都没发生
    _ictx = dict(ctx, key=("res/data_routes.py", "_do_data_dir_migrate", "src.harness.consts"))
    for bad in _mk:
        assert LACK_JUDGES["migrate_rebind"](bad, _ictx) != [], bad
    seen, first = set(), None
    for domain, role in combos():
        items = d6_items(domain, role)
        if not items:
            continue
        res = degraded(domain, role)
        rep = (res.get("behavior") or {}).get("d6") or {}
        assert check_d6(rep, items, d6_ctx(res)) == []
        first = first or (res, items)
        for it in items:
            assert not rep["%s::%s" % (it["file"], it["func"])]["raised"]
            seen.add((it["file"], it["func"]))
    assert seen == site_keys(), "这些依赖点没有任何移域组合验到它：%s" % sorted(site_keys() - seen)
    res, items = first
    rep = res["behavior"]["d6"]
    key = "%s::%s" % (items[0]["file"], items[0]["func"])
    r = copy.deepcopy(rep)
    del r[key]                                                    # 没报这一点
    assert any("没有报降级观察" in t for _, t in check_d6(r, items, d6_ctx(res)))
    r = copy.deepcopy(rep)
    r[key] = {"obs": None, "raised": "ModuleNotFoundError: No module named 'src.x'"}
    bad = check_d6(r, items, d6_ctx(res))                         # 调用抛了 = 没有降级
    assert any("抛了" in t and "ModuleNotFoundError" in t for _, t in bad), _fmt(bad)
    assert _kinds(check_d6(rep, [], d6_ctx(res))) == {"D6"}       # 清单空了 = 空转
    assert _kinds(check_d6(None, items, d6_ctx(res))) == {"D6"}   # 根本没走行为阶段


def test_d6_holds_only_when_the_domain_is_missing(sandbox, base):
    """对照（真实进程）：把同一批调用放到**域都在**的进程里再跑一遍，降级预期必须不成立
    ——域都在时保护分支一次都不走，返回的是正常值。不这么做，判别恒真，D6 什么都证明不了。
    HOLDS_WHEN_PRESENT 里登记的例外必须仍然成立；原因不在了（沙箱里装上了内置运行时）
    这里就红，由人重新判。"""
    intact = {role: _run_sandbox(sandbox, role, "-d6-intact", d6=d6_items(None, role)) for role in OFFLOAD}
    hold = site_keys() & set(HOLDS_WHEN_PRESENT)
    assert hold and hold < site_keys(), "空转：没有例外 / 全是例外——对照组没有意义"
    held, failed = set(), set()
    for role in OFFLOAD:
        res = intact[role]
        rep = (res.get("behavior") or {}).get("d6") or {}
        for it in d6_items(None, role):
            key = (it["file"], it["func"])
            one = check_d6(rep, [it], d6_ctx(res))
            if key in HOLDS_WHEN_PRESENT:
                assert one == [], (role, key, _fmt(one))
            else:
                assert _kinds(one) == {"D6"}, (role, key, _fmt(one))
            (held if not one else failed).add(key)
    assert held == hold, sorted(held ^ hold)
    assert failed == site_keys() - hold, sorted(failed)


# =====================================================================
# 真实进程的反向自检：变异一律在沙箱副本上做
# =====================================================================

@contextlib.contextmanager
def _mutated(path, rewrite):
    """改掉沙箱副本里的一个文件，用完写回原字节。rewrite：源码文本（统一成 LF）→ 新文本；
    新旧一样就是变异没有落到位。BOM 与换行风格原样留着。"""
    raw = path.read_bytes()
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    text = raw[len(bom):].decode("utf-8")
    lf = text.replace("\r\n", "\n")
    new = rewrite(lf)
    assert new != lf, "变异没有落到位（新旧文本一样）：%s" % path
    # 刚写完的副本可能正被安全软件扫描：带上界重试；真写不进去时，文件没变就只让本用例
    # 失败，变了才记进 POISONED——这份副本是共享的，之后从它起子进程的用例会被拦下
    RUN.write_back(path, bom + (new.replace("\n", "\r\n") if "\r\n" in text else new).encode("utf-8"),
                   original=raw)
    try:
        yield
    finally:
        RUN.write_back(path, raw)


def _plugin_file(sandbox, plugin):
    return sandbox / "src" / plugin.capability_domain() / "plugin.py"


_REQUIRE = re.compile(r"requires=\(([^)]*)\),")


def _requires_mutated(sandbox, plugin, make_new):
    """改掉沙箱副本里**属于这个插件的**那条 ``requires=(…),``。一个 plugin.py 可以声明
    多个插件（harness 三个）：从它的 ``name="…"`` 往后找第一处 requires。括号里的名字
    集合必须等于它的声明——对不上就是变异没有落到位。"""
    def rewrite(text):
        m = _REQUIRE.search(text, text.index('name="%s"' % plugin.name))
        assert m, "src/%s/plugin.py 的 %s 里找不到 requires=(…)," % (plugin.capability_domain(), plugin.name)
        names = tuple(re.findall(r'"([^"]+)"', m.group(1)))
        assert names == tuple(plugin.requires), (
            "src/%s/plugin.py 的 %s 里 requires=(…) 写的是 %s，与它的声明 %s 不一致——变异没有落到位"
            % (plugin.capability_domain(), plugin.name, names, plugin.requires))
        return text[:m.start()] + make_new(names) + text[m.end():]     # 只换这一处
    return _mutated(_plugin_file(sandbox, plugin), rewrite)


def _fmt_requires(names):
    # 单个元素带尾逗号才是元组（与源码写法一致）
    return "requires=(%s%s)," % (", ".join('"%s"' % n for n in names), "," if len(names) == 1 else "")


def _run_sandbox(sandbox, role, tag, crash_ok=False, d6=None):
    """从沙箱副本起一个子进程（探活清单带哨兵对照，不验 W5），先过隔离自报与闸门。
    crash_ok=True：预期入口会崩（变异要的就是崩）——那种情况只认装好后的闸门自检。
    d6 给了就走行为阶段的 D6 清单。"""
    res = RUN.run(role, sandbox.parent, src_root=sandbox, tag=tag,
                  probes=RUN.probe_list(role) + [SENTINEL],
                  behavior={"d6": d6} if d6 is not None else None, w5=False)
    _precheck(res, crashed_ok=crash_ok)
    assert os.path.normcase(res["root"]) == os.path.normcase(os.path.realpath(str(sandbox)))
    return res


def d6_ctx(res):
    return {"state_dir": res["state_dir"]}


def _a_domain_with_capability(role="main"):
    """一个在 role 进程里有插件、且插件声明了 provides 的域——变异里拿它的一个子模块
    当「被引用的业务域模块」。"""
    for domain in domains():
        ps = [p for p in declarations()
              if p.capability_domain() == domain and p.process in (role, "both") and p.provides]
        if ps:
            return domain, "src.%s" % domain, ps[0].provides[0]
    raise AssertionError("样本不成立：%s 进程里没有「声明了 provides」的域" % role)


def _top_level_import_of(text, module, name):
    """在 server.py 最后一条顶层 ``from src.… import`` 之后再加一条对业务域的引用。
    用 ast 找位置：不靠某个固定的行号。"""
    last = max(n.end_lineno for n in ast.parse(text).body
               if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("src.")
               and n.col_offset == 0)
    assert last, "server.py 里没有顶层的 from src.… import"
    lines = text.split("\n")
    lines.insert(last, "from %s import %s  # fc-mutant" % (module, name))
    return "\n".join(lines)


def _lazy_import_in(text, route, module, name):
    """给 server.py 里 ``@app.route(<route>)`` 的处理函数体第一行加一句函数体内 import
    （KNOWN_D5_500 那 7 条的形态）。用 ast 找处理函数，不靠函数名。"""
    for node in ast.parse(text).body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr == "route" and dec.args
                    and isinstance(dec.args[0], ast.Constant) and dec.args[0].value == route):
                first = node.body[0]
                lines = text.split("\n")
                lines.insert(first.lineno - 1, "%sfrom %s import %s  # fc-mutant"
                             % (" " * first.col_offset, module, name))
                return "\n".join(lines)
    raise AssertionError("server.py 里找不到 @app.route(%r)" % route)


def _a_handwritten_probe(base):
    """一条属于 server.py 手写路由（不属于任何插件）、基线 200、没登记为例外的被探接口。"""
    registered = {p for items in KNOWN_D5_500.values() for p in items}
    for p in sorted(base["main"]["probes"]):
        if (_probe_owner(base["main"]["url_map"], p) is None
                and base["main"]["probes"][p] == 200 and p not in registered):
            return p
    raise AssertionError("样本不成立：找不到「手写路由、基线 200、未登记」的被探接口")


def test_sandbox_a_new_top_level_reference_to_a_domain_lights_up_d1(sandbox, base, degraded):
    """拆 server.py 之前最可能发生的回退：组装根又多了一处顶层对业务域的引用。域都在
    时它完全无害（对照：入口正常、四项结构事实与声明一致）；移走那个域，主进程在导入期
    就崩——第二处 D1，没有登记，必须红。"""
    domain, module, name = _a_domain_with_capability("main")
    server = sandbox / "src" / "server.py"
    with _mutated(server, lambda text: _top_level_import_of(text, module, name)):
        intact = _run_sandbox(sandbox, "main", "-top-ref-intact")       # 对照：域都在
        assert check_structure(intact, None, "main", base["main"]) == []
        with removed(sandbox, domain):
            res = _run_sandbox(sandbox, "main", "-top-ref-removed", crash_ok=True)
    assert res["crashed"][0] == "ModuleNotFoundError" and module in res["crashed"][1], res.get("crashed")
    bad = check_degrade(res, domain, "main", base["main"])
    assert _kinds(bad) == {"D1"} and any("未登记" in t for _, t in bad), _fmt(bad)
    # 对照：同一份比对拿到没变异的「移走同一个域」上是干净的
    assert check_degrade(degraded(domain, "main"), domain, "main", base["main"]) == []


def test_sandbox_a_new_lazy_import_in_a_handwritten_route_lights_up_d5(sandbox, base, degraded):
    """第二可能发生的：server.py 的手写路由里，处理函数又在函数体内 import 某个域的模块
    （KNOWN_D5_500 那 7 条的形态，第 8 条）。域都在时无害；移走那个域，这条接口 500——
    没有登记，D5 必须红，而且只有 D5 红（其余四项不受这一句的影响）。"""
    domain, module, name = _a_domain_with_capability("main")
    route = _a_handwritten_probe(base)
    server = sandbox / "src" / "server.py"
    with _mutated(server, lambda text: _lazy_import_in(text, route, module, name)):
        intact = _run_sandbox(sandbox, "main", "-lazy-ref-intact",       # 对照：域都在
                              d6=d6_items(None, "main"))
        assert check_degrade(intact, None, "main", base["main"]) == []
        with removed(sandbox, domain):
            res = _run_sandbox(sandbox, "main", "-lazy-ref-removed", d6=d6_items(domain, "main"))
    assert res["probes"][route] == 500, (route, res["probes"].get(route))
    bad = check_degrade(res, domain, "main", base["main"])
    assert _kinds(bad) == {"D5"}, _fmt(bad)
    assert any(route in t and "没声明的依赖" in t for _, t in bad), _fmt(bad)
    # 对照：同一份比对拿到没变异的「移走同一个域」上是干净的
    assert check_degrade(degraded(domain, "main"), domain, "main", base["main"]) == []


def test_sandbox_a_dangling_requires_lights_up_d2_and_d3(sandbox, base):
    """声明里多写一个不存在的 requires：registry 把那个插件跳过并记错——与「不移走任何
    域」的声明推导对不上，D2、D3 必须红。期望只从未变异的真实源码算：这样红的原因
    才是「声明与挂载不一致」，而不是期望跟着结果走。"""
    p = next((p for p in declarations() if p.requires and p.process == "main"), None)
    assert p is not None, "样本不成立：没有任何主进程侧插件声明 requires"
    with _requires_mutated(sandbox, p, lambda names: _fmt_requires(names + ("fc-nowhere",))):
        res = _run_sandbox(sandbox, "main", "-dangling")
    bad = check_structure(res, None, "main", base["main"])           # 不移走任何域的期望
    assert {"D2", "D3"} <= _kinds(bad), _fmt(bad)
    assert any(p.name in t for k, t in bad if k == "D2"), _fmt(bad)    # 点名被跳过的插件
    assert any("fc-nowhere" in t for _, t in bad), _fmt(bad)           # 点名那条悬空的依赖
    # 对照：同一份比对拿到没变异的基线上是干净的
    assert check_structure(base["main"], None, "main", base["main"]) == []


def test_sandbox_removing_the_require_that_hides_a_hard_dependency_lights_up_d3(sandbox, base):
    """requires 是声明出来的依赖：缺了它，失败发生在挂载期，由 registry 接住、记成
    「依赖缺失」。把 vcs 的这句声明删掉（它的 plugin.py 写明了理由：vcs/api.py 顶层
    import editor.file_tree），再移走 editor——失败退回成蓝图模块导入期的裸
    ImportError。插件集合还是对的（D2 不红），只有 D3 红：记的是别的错，不是声明推导
    出的那条。样本不成立了（vcs 的依赖改成函数内的了）这里会红，由人换样本。"""
    p = next((x for x in declarations() if x.name == "vcs"), None)
    assert p is not None and p.requires == ("editor",), '样本不成立：vcs 不再 requires=("editor",)'
    with _requires_mutated(sandbox, p, lambda names: ""):
        with removed(sandbox, "editor"):
            res = _run_sandbox(sandbox, "main", "-no-requires")
    exp = expected_without("editor", "main")                          # 期望按真实声明来
    assert check_d2(res, exp) == [], _fmt(check_d2(res, exp))          # 插件集合恰好还是对的
    bad = check_d3(res, exp, plugins_of("editor", "main"))
    assert _kinds(bad) == {"D3"}, _fmt(bad)
    # 两条都要报：声明推导出的那条「依赖缺失」没记；记上的是蓝图模块导入期的裸 ModuleNotFoundError
    assert any("依赖缺失」的记录不符" in t and "vcs" in t for _, t in bad), _fmt(bad)
    assert any("ModuleNotFoundError" in t and "vcs" in t and "src.editor" in t for _, t in bad), _fmt(bad)


def test_sandbox_a_step_after_entry_that_fails_is_not_read_as_an_entry_crash(sandbox, degraded):
    """「入口之后的步骤抛了」不冒充「入口崩溃」：移走 doc、不关 W5——入口走得好好的，
    W5 第一行 ``from src.doc import doc_tools`` 抛。第一版把这一步记成 crashed，D1 对
    (doc, main) 就会得出与事实相反的结论。"""
    with removed(sandbox, "doc"):
        res = RUN.run("main", sandbox.parent, src_root=sandbox, tag="-w5-on", w5=True)
    assert RUN.check_self_report(res) == []
    assert "crashed" not in res and res["_returncode"] == 0, res.get("crashed")
    assert res["after_entry_error"][:2] == ["W5", "ModuleNotFoundError"], res["after_entry_error"]
    with pytest.raises(AssertionError) as e:
        RUN.gate(res)
    assert "入口之后的「W5」一步抛了" in str(e.value)
    # 对照：同一个副本、关掉 W5 → 没有这一项，gate 通过；开关确实关掉了（没报 w5）
    off = degraded("doc", "main")
    assert "after_entry_error" not in off and "w5" not in off
    RUN.gate(off)


def test_sandbox_removing_the_guard_of_a_dependency_point_lights_up_d6(sandbox, base, degraded):
    """把 doc_tools._res_boot 的 try/except 删掉（有人觉得「res 域一定在」而顺手清理）：
    域都在时完全看不出来（对照：结构四项与声明一致）；移走 res，再调用它就直接抛——
    D6 必须红，而且只红这一点。"""
    old = ("    try:\n"
           "        from src.res import res_boot\n"
           "    except ImportError:\n"
           "        return None\n"
           "    return res_boot\n")
    new = ("    from src.res import res_boot\n"
           "    return res_boot\n")

    def strip_guard(text):
        assert text.count(old) == 1, "doc_tools._res_boot 的形态变了（出现 %d 次）——变异没有落到位" % text.count(old)
        return text.replace(old, new)

    target = ("doc/doc_tools.py", "_res_boot")
    domain, role = next((d, r) for d, r in combos()
                        if any((it["file"], it["func"]) == target for it in d6_items(d, r)))
    with _mutated(sandbox / "src" / "doc" / "doc_tools.py", strip_guard):
        intact = _run_sandbox(sandbox, role, "-no-guard-intact")   # 对照：域都在
        assert check_structure(intact, None, role, base[role]) == []
        with removed(sandbox, domain):
            res = _run_sandbox(sandbox, role, "-no-guard-removed", d6=d6_items(domain, role))
    bad = check_d6(res["behavior"]["d6"], d6_items(domain, role), d6_ctx(res))
    assert len(bad) == 1 and _kinds(bad) == {"D6"}, _fmt(bad)      # 只红这一点
    assert "_res_boot" in bad[0][1] and "抛了" in bad[0][1] and "ModuleNotFoundError" in bad[0][1], _fmt(bad)
    # 对照：未变异的「移走同一个域」上 D6 是干净的
    off = degraded(domain, role)
    assert check_d6(off["behavior"]["d6"], d6_items(domain, role), d6_ctx(off)) == []
