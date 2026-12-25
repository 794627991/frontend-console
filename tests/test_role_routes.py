# -*- coding: utf-8 -*-
"""第 2 层：URL 归属与路由清单——一条 URL 恰好由哪个进程提供、处理函数是谁。

设计：docs/设计历史/设计_角色化测试_2026-12-04.md 第二节。「拆 server.py」会把 108 条规则换
进程内的位置，这里是它唯一的行为安全网。三个角色的 url_map 明细来自共用的子进程
报告（conftest.py 的 role_results），不另起进程。

八条不变式（编号同设计稿 2.2）：

| R1 | main − inline 恰好等于 offload 专属规则（登记在下方，是结构化的清单不是数字） |
| R2 | inline − main 恰好等于 worker 减去它自己的两条入口与 Flask 内置 static |
| R3 | main ∩ worker 恰好只有 static |
| R4 | 同一 (规则, 方法集) 在 main 与 inline 的 endpoint 一致 |
| R5 | 重定向目标下 worker 至少有一条真实规则；worker 的规则除三条外全部被重定向目标覆盖 |
| R6 | 前端 workerbase.js 的 PRE / EXACT 与主进程重定向的前缀集 / 精确端点集双向相等 |
| R7 | 路由清单快照：main / worker 各自的 (规则, 方法集, 处理函数名) 与 tests/route_inventory.json 恰好一致 |
| R8 | 只读接口探活：默认只探基线 tests/route_probe_baseline.json 里已有的（= 登记时审过调用链的），状态码等于基线；新出现的只读接口先报出来，**不探**——审过再登记（先审后探，见 role_runner.probe_list） |

每条集合断言都是恰好相等；「解析不到」「读不到」一律报错，不许跳过。
"""
import copy
import importlib.util
import json
import os
import re
import shutil

# AGENTS.md：起子进程的测试文件要在顶部显式设血缘标记（第二道）
os.environ.setdefault("FC_TEST_CHILD", "1")

import pytest  # noqa: E402


def _runner():
    """按路径加载共用的启动器（不依赖 pytest 的 import 模式；conftest.py 的夹具
    role_results 用的也是它）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("_role_runner_for_routes",
                                                  os.path.join(here, "helpers", "role_runner.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


RUN = _runner()
ROOT, TEMP_ROOT = RUN.ROOT, RUN.TEMP_ROOT
_gate = RUN.gate

INVENTORY = os.path.join(ROOT, "tests", "route_inventory.json")
WORKERBASE = os.path.join(ROOT, "web", "js", "workerbase.js")

# ---- 登记：offload 形态下主进程才有的规则 ----------------------------------------
# 单进程形态里真蓝图就挂在同一进程，用不着它们。结构化的登记比登记「15 条」这个数
# 严：重定向前缀 5 个 × 2 条（本路径 + <path:sub>）、精确端点清单、worker_endpoint 1 条。
# 与 src/server.py 文件尾「Claude worker 兜底重定向」、web/js/workerbase.js 的
# PRE / EXACT 是同一份契约的三处落点——改任何一处，R1 / R5 / R6 会点名另外两处没跟上。
RELAY_PREFIXES = ("/api/harness", "/api/lanzi", "/api/proxy", "/api/usage",
                  "/api/claude/profiles")
RELAY_EXACT = ("/api/claude/api_config", "/api/claude/models_probe",
               "/api/claude/settings_open", "/api/claude/provision",
               "/api/claude/providers", "/api/claude/providers/connect")
# server.py 的 _CW_METHODS（HEAD / OPTIONS 是 Flask 自动加的，不记在方法集里）
RELAY_METHODS = ("DELETE", "GET", "PATCH", "POST", "PUT")
# worker 入口自己的两条 + 每个 Flask 应用都有的内置 static：三个角色比较时的已知例外
WORKER_OWN = {("/health", ("GET",)), ("/worker_shutdown", ("POST",))}
FLASK_STATIC = ("/static/<path:filename>", ("GET",))


# ---------------------------------------------------------------------
# 取集合
# ---------------------------------------------------------------------

def rules(res):
    """{(规则, 方法集): endpoint}。"""
    return {(r["rule"], tuple(r["methods"])): r["endpoint"] for r in res["url_map"]}


def handlers(res):
    """{(规则, 方法集): 处理函数名}——路由清单快照的稳定键。"""
    return {(r["rule"], tuple(r["methods"])): r["handler"] for r in res["url_map"]}


def by_role(roles):
    return {role: rules(roles[role]) for role in RUN.ROLES}


def relay_targets(main):
    """主进程重定向规则的目标集合：通配规则取前缀，精确端点取整条。按 endpoint 识别，
    不读源码。"""
    targets = set()
    for (rule, _ms), endpoint in main.items():
        if endpoint == "claude_worker_relay":
            targets.add(rule.split("/<path", 1)[0])
        elif endpoint.startswith("claude_relay_"):
            targets.add(rule)
    return targets


def offload_only_expected():
    exp = {}
    for p in RELAY_PREFIXES:
        exp[(p, RELAY_METHODS)] = "claude_worker_relay"
        exp[(p + "/<path:sub>", RELAY_METHODS)] = "claude_worker_relay"
    for e in RELAY_EXACT:
        exp[(e, RELAY_METHODS)] = "claude_relay_" + e.replace("/", "_")
    exp[("/api/worker_endpoint", ("GET",))] = "worker_endpoint"
    return exp


# ---------------------------------------------------------------------
# 比对（纯函数；变异用例直接拿它们验红）
# ---------------------------------------------------------------------

def _fmt_keys(keys):
    return sorted("%s [%s]" % (k[0], ",".join(k[1])) for k in keys)


def check_r1(S):
    """main − inline 恰好等于登记的 offload 专属规则（含 endpoint）。"""
    main, inline = S["main"], S["inline"]
    exp = offload_only_expected()
    extra = {k: v for k, v in main.items() if k not in inline}
    bad = []
    miss = {k: (v, exp.get(k)) for k, v in exp.items() if extra.get(k) != v}
    if miss:
        bad.append(("R1", "主进程缺少登记的 offload 专属规则（或 endpoint 不对）：期望 → 实际 %s"
                    % sorted("%s [%s] %r → %r" % (k[0], ",".join(k[1]), e, g) for k, (e, g) in miss.items())))
    more = {k: v for k, v in extra.items() if k not in exp}
    if more:
        bad.append(("R1", "主进程有、单进程形态没有、又没登记的规则：%s——offload 专属规则清单变了，"
                          "登记（RELAY_PREFIXES / RELAY_EXACT）要跟着改" % _fmt_keys(more)))
    leak = set(exp) & set(inline)
    if leak:
        bad.append(("R1", "offload 专属规则出现在单进程形态里：%s" % _fmt_keys(leak)))
    return bad


def check_r2(S):
    """inline − main 恰好等于 worker − {health, worker_shutdown, static}。"""
    want = set(S["worker"]) - WORKER_OWN - {FLASK_STATIC}
    got = set(S["inline"]) - set(S["main"])
    if want != got:
        return [("R2", "单进程形态比主进程多出来的规则 != worker 承载的规则：缺 %s；多 %s"
                % (_fmt_keys(want - got), _fmt_keys(got - want)))]
    return []


def check_r3(S):
    """main ∩ worker 恰好只有 Flask 内置 static：offload 形态下一条 URL 只有一个进程提供。"""
    both = set(S["main"]) & set(S["worker"])
    if both != {FLASK_STATIC}:
        return [("R3", "主进程与 worker 同串的规则不是恰好 static 一条：多 %s；少 %s"
                % (_fmt_keys(both - {FLASK_STATIC}), _fmt_keys({FLASK_STATIC} - both)))]
    return []


def check_r4(S):
    """同一 (规则, 方法集) 在 main 与 inline 的 endpoint 一致。"""
    diff = [(k, S["main"][k], S["inline"][k]) for k in sorted(set(S["main"]) & set(S["inline"]))
            if S["main"][k] != S["inline"][k]]
    return [("R4", "同一条规则在两个形态的 endpoint 不一致：%s" % diff[:8])] if diff else []


def _covers(target, rule):
    return rule == target or rule.startswith(target + "/")


def check_r5(S):
    """重定向目标 ↔ worker 真实规则，双向覆盖。"""
    main, worker = S["main"], S["worker"]
    targets = relay_targets(main)
    bad = []
    empty = sorted(t for t in targets if not any(_covers(t, rule) for rule, _ms in worker))
    if empty:
        bad.append(("R5", "重定向目标之下 worker 没有任何规则——307 过去就是 404：%s" % empty))
    unc = sorted(rule for rule, ms in worker
                 if (rule, ms) not in WORKER_OWN and (rule, ms) != FLASK_STATIC
                 and not any(_covers(t, rule) for t in targets))
    if unc:
        bad.append(("R5", "worker 的规则没有任何重定向目标覆盖（沿用主端口地址的调用方到不了）：%s" % unc))
    return bad


def check_r6(S, wb_text=None):
    """前端 workerbase.js 的 PRE / EXACT ↔ 主进程重定向的前缀集 / 精确端点集。"""
    main = S["main"]
    text = read_workerbase() if wb_text is None else wb_text
    front = parse_workerbase(text)
    # 精确端点与通配前缀的区分按后端的 endpoint：claude_relay_* 是精确端点
    back_prefix = {rule.split("/<path", 1)[0] for (rule, _ms), ep in main.items() if ep == "claude_worker_relay"}
    back_exact = {rule for (rule, _ms), ep in main.items() if ep.startswith("claude_relay_")}
    bad = []
    # offload 形态下前端的能力门为真：无条件改写的前缀 + 能力门内的前缀 = 后端重定向前缀集
    front_prefix = set(front["prefix_always"]) | set(front["prefix_full"])
    if front_prefix != back_prefix:
        bad.append(("R6", "前端改写到 worker 的前缀集 != 后端重定向前缀集：前端多 %s；后端多 %s"
                    % (sorted(front_prefix - back_prefix), sorted(back_prefix - front_prefix))))
    if set(front["exact_full"]) != back_exact:
        bad.append(("R6", "前端改写到 worker 的精确端点集 != 后端精确重定向集：前端多 %s；后端多 %s"
                    % (sorted(set(front["exact_full"]) - back_exact), sorted(back_exact - set(front["exact_full"])))))
    if not set(front["prefix_always"]) <= back_prefix:
        bad.append(("R6", "前端无条件改写的前缀里有后端不重定向的：%s"
                    % sorted(set(front["prefix_always"]) - back_prefix)))
    return bad


def read_workerbase():
    with open(WORKERBASE, encoding="utf-8-sig") as f:
        return f.read()


def parse_workerbase(text):
    """workerbase.js 的三处数组字面量 → {prefix_always, prefix_full, exact_full}。

    结构是写死的（classic 脚本、IIFE 内的局部变量，取不到只能静态解析）：
        var PRE = [...];            无条件改写的前缀
        if (FULL) { PRE = PRE.concat([...]); EXACT = [...]; }
    任何一处解析不到都抛错——静默返回空集等于这条契约不设防。
    """
    m = re.search(r"if \(FULL\) \{\n", text)
    assert m, "workerbase.js 里找不到 `if (FULL) {`：能力门的结构变了，R6 的解析要跟着改"
    full_start = m.end()
    full_end = text.find("\n  }", full_start)
    assert full_end > 0, "workerbase.js 的 if (FULL) 块找不到结尾"

    def arr(pattern, what, inside_full):
        hits = list(re.finditer(pattern, text))
        assert len(hits) == 1, "workerbase.js 里 %s 应恰好出现 1 次，实际 %d 次——结构变了，R6 的解析要跟着改" % (what, len(hits))
        in_block = full_start < hits[0].start() < full_end
        assert in_block == inside_full, "workerbase.js 里 %s 应该%s if (FULL) 块内，实际%s" % (
            what, "在" if inside_full else "不在", "在" if in_block else "不在")
        return tuple(re.findall(r"""['"]([^'"]+)['"]""", hits[0].group(1)))

    return {
        "prefix_always": arr(r"var PRE = \[([^\]]*)\]", "var PRE = […]", False),
        "prefix_full": arr(r"PRE = PRE\.concat\(\[([^\]]*)\]\)", "PRE = PRE.concat([…])", True),
        "exact_full": arr(r"(?<!var )EXACT = \[([^\]]*)\]", "if (FULL) 里的 EXACT = […]", True),
    }


def load_inventory():
    with open(INVENTORY, encoding="utf-8") as f:
        return json.load(f)


def inventory_rows(res):
    """快照行：(规则, 方法集, 处理函数名)。"""
    return {(rule, ms, h) for (rule, ms), h in handlers(res).items()}


def check_r7(S, H, inv):
    """路由清单快照：main / worker 各自的 (规则, 方法集, 处理函数名) 恰好一致。"""
    bad = []
    for role in ("main", "worker"):
        want = {(r[0], tuple(r[1]), r[2]) for r in inv.get(role) or []}
        got = {(rule, ms, h) for (rule, ms), h in H[role].items()}
        if want != got:
            miss = sorted(want - got)
            more = sorted(got - want)
            bad.append(("R7", "%s 的路由清单与快照不符：快照里有、现在没有 %s；现在有、快照里没有 %s"
                        "——路由是有意增删 / 改名的话，跑 FC_UPDATE_ROUTE_INVENTORY=1 更新快照"
                        % (role, miss[:6], more[:6])))
    return bad


def _kinds(bad):
    return {k for k, _ in bad}


def _fmt(bad):
    return "\n".join("[%s] %s" % b for b in bad)


# =====================================================================
# 不变式
# =====================================================================

@pytest.fixture()
def roles(role_results):
    return role_results


def test_everything_is_derived_from_a_real_report(roles):
    """空转自检：三个角色的报告都带着 url_map 明细，且不是空的。"""
    for role in RUN.ROLES:
        rows = roles[role].get("url_map") or []
        assert len(rows) >= 20, "%s 的 url_map 明细太少（%d 条）——启动器没报或报漏了" % (role, len(rows))
        for r in rows:
            assert r["methods"] and r["endpoint"] and r["handler"], (role, r)


def test_main_minus_inline_is_exactly_the_offload_only_rules(roles):
    """R1。"""
    bad = check_r1(by_role(roles))
    assert bad == [], _fmt(bad)


def test_inline_minus_main_is_exactly_what_the_worker_serves(roles):
    """R2。"""
    bad = check_r2(by_role(roles))
    assert bad == [], _fmt(bad)


def test_main_and_worker_share_only_the_flask_static_route(roles):
    """R3。"""
    bad = check_r3(by_role(roles))
    assert bad == [], _fmt(bad)


def test_same_rule_has_the_same_endpoint_in_both_forms(roles):
    """R4。"""
    bad = check_r4(by_role(roles))
    assert bad == [], _fmt(bad)


def test_relay_targets_and_worker_rules_cover_each_other(roles):
    """R5。"""
    bad = check_r5(by_role(roles))
    assert bad == [], _fmt(bad)


def test_frontend_rewrite_lists_match_backend_relay_lists(roles):
    """R6：跨语言契约。"""
    S = by_role(roles)
    # 对照：重定向目标非空（否则是空集比空集）
    assert relay_targets(S["main"]) == set(RELAY_PREFIXES) | set(RELAY_EXACT), sorted(relay_targets(S["main"]))
    bad = check_r6(S)
    assert bad == [], _fmt(bad)


def test_route_inventory_matches_the_snapshot(roles):
    """R7。"""
    S = by_role(roles)
    H = {role: handlers(roles[role]) for role in ("main", "worker")}
    if os.environ.get("FC_UPDATE_ROUTE_INVENTORY") == "1":
        # 显式更新入口（平时只比对）：FC_UPDATE_ROUTE_INVENTORY=1 python -m pytest tests/test_role_routes.py
        write_inventory(H)
    bad = check_r7(S, H, load_inventory())
    assert bad == [], _fmt(bad)


def write_inventory(H):
    """每条规则一行（332 条规则两三百行，评审时的 diff 一眼能看出哪条变了）。"""
    body = []
    for role in ("main", "worker"):
        rows = sorted([rule, list(ms), h] for (rule, ms), h in H[role].items())
        body.append(' "%s": [\n%s\n ]' % (role, ",\n".join("  " + json.dumps(r, ensure_ascii=False) for r in rows)))
    with open(INVENTORY, "w", encoding="utf-8", newline="\n") as f:
        f.write("{\n" + ",\n".join(body) + "\n}\n")


# ---- R8 只读接口全部探活 -------------------------------------------------------

def derived_gets(rows):
    """url_map 明细里「方法仅 GET、无路径参数」的规则集合。"""
    return {r["rule"] for r in rows if r["methods"] == ["GET"] and "<" not in r["rule"]}


def load_probe_baseline():
    with open(RUN.PROBE_BASELINE, encoding="utf-8") as f:
        return json.load(f)


def write_probe_baseline(roles):
    out = {}
    for role in ("main", "worker"):
        want = derived_gets(roles[role]["url_map"]) - set(RUN.PROBE_SKIP[role])
        out[role] = {p: roles[role]["probes"].get(p) for p in sorted(want)}
    with open(RUN.PROBE_BASELINE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")


def check_r8(rows, probes, base, skip):
    """三件事：登记的不探例外没有过期；探活清单 == 基线的键集；每条状态码 == 基线。

    「探活清单 == 基线的键集」比的是推导全集减去例外，而默认那一轮只探基线里已有的
    （role_runner.probe_list，先审后探）——所以新出现的只读接口在这里报出来、这一轮
    并没有探过它。处置顺序固定：先看它的调用链（外部命令 / 联网 / 写用户目录），过了
    再设 FC_UPDATE_ROUTE_PROBES=1 跑一轮探它并把状态码写进基线；不过就登记 PROBE_SKIP。"""
    bad = []
    for role in ("main", "worker"):
        derived = derived_gets(rows[role])
        for p in sorted(set(skip[role]) - derived):
            bad.append(("R8", "%s 的不探例外 %s 已经不是「仅 GET、无路径参数」的规则——登记过期"
                                "（role_runner.PROBE_SKIP），删掉它" % (role, p)))
        want = derived - set(skip[role])
        have = set(base.get(role) or {})
        if want != have:
            bad.append(("R8", "%s 的探活清单与基线不符：新出现的只读接口 %s（这一轮没有探它——先审它的调用链，"
                                "过了再设 FC_UPDATE_ROUTE_PROBES=1 跑一轮探它并更新基线，不过就登记为不探）；"
                                "基线里有而现在推导不出的 %s" % (role, sorted(want - have), sorted(have - want))))
        for path in sorted(want & have):
            got = probes[role].get(path, "<没探>")
            if got != base[role][path]:
                bad.append(("R8", "%s GET %s → %r（基线 %r）" % (role, path, got, base[role][path])))
    return bad


def test_every_read_only_get_is_probed_and_answers_as_baselined(roles):
    """R8：清单从 url_map 推导（减去登记的不探例外），每条的状态码等于基线。

    默认那一轮只探基线里已有的接口（先审后探）；基线里没有的新接口由 check_r8 报出来、
    不被探活。基线里登记过的接口**必须真的被探了**——漏探一条，那一条的「状态码等于
    基线」就是空比空（见下方对 probes 键集的核对）。"""
    rows = {role: roles[role]["url_map"] for role in ("main", "worker")}
    probes = {role: roles[role]["probes"] for role in ("main", "worker")}
    if os.environ.get("FC_UPDATE_ROUTE_PROBES") == "1":
        # 显式更新入口（平时只比对）：新接口审过调用链之后
        #     FC_UPDATE_ROUTE_PROBES=1 python -m pytest tests/test_role_routes.py
        # 这一轮探推导出的全部只读接口（含基线里没有的），把状态码写进基线。
        # 先审后探是规矩不是建议：外部命令闸门只拦「起新进程」，拦不住联网、写注册表、
        # 按 %APPDATA% 铺文件——一条带这些副作用的新 GET，不该在它被登记之前就在三个
        # 角色子进程里各执行一遍
        write_probe_baseline(roles)
    base = load_probe_baseline()
    # 空转自检：两个角色的推导清单都远不止个位数，例外也确实扣掉了东西
    assert len(derived_gets(rows["main"])) > 50 and len(derived_gets(rows["worker"])) > 20
    assert set(RUN.PROBE_SKIP["main"]) < derived_gets(rows["main"])
    assert set(RUN.PROBE_SKIP["worker"]) < derived_gets(rows["worker"])
    if os.environ.get("FC_UPDATE_ROUTE_PROBES") != "1":
        # 基线里登记过的每一条都真的探过（「<没探>」由 check_r8 报）；这一轮没有探基线外的
        for role in ("main", "worker"):
            assert set(base.get(role) or ()) <= set(probes[role]), (
                "%s 基线里有、这一轮没探的接口：%s" % (role, sorted(set(base.get(role) or ()) - set(probes[role]))))
            assert not (set(probes[role]) & set(RUN.PROBE_SKIP[role])), "登记为不探的接口被探了：%s" % (
                sorted(set(probes[role]) & set(RUN.PROBE_SKIP[role])))
    bad = check_r8(rows, probes, base, RUN.PROBE_SKIP)
    assert bad == [], "\n".join("[%s] %s" % b for b in bad[:40])


# =====================================================================
# 反向自检：每一类都要有一个已知该报的坏样本证明它会报
# =====================================================================

def _one_relay(main):
    return next(k for k, v in main.items() if v == "claude_worker_relay")


def test_r1_goes_red(roles):
    S = by_role(roles)
    assert check_r1(S) == []                                    # 对照：原样不报
    r = copy.deepcopy(S)
    del r["main"][_one_relay(r["main"])]                        # 少一条登记的
    assert "R1" in _kinds(check_r1(r)) and any("缺少" in t for _, t in check_r1(r)), _fmt(check_r1(r))
    r = copy.deepcopy(S)
    r["main"][("/api/sneaky", ("GET",))] = "sneaky"             # 多一条没登记的
    bad = check_r1(r)
    assert "R1" in _kinds(bad) and any("/api/sneaky" in t for _, t in bad), _fmt(bad)
    r = copy.deepcopy(S)
    k = _one_relay(r["main"])
    r["inline"][k] = r["main"][k]                               # offload 专属的出现在单进程形态里
    assert any("单进程形态里" in t for _, t in check_r1(r)), _fmt(check_r1(r))


def test_r2_r3_go_red(roles):
    S = by_role(roles)
    assert check_r2(S) == [] and check_r3(S) == []              # 对照
    r = copy.deepcopy(S)
    k = next(k for k in r["worker"] if k not in WORKER_OWN and k != FLASK_STATIC)
    del r["worker"][k]                                          # worker 少一条
    assert "R2" in _kinds(check_r2(r)), _fmt(check_r2(r))
    r = copy.deepcopy(S)
    r["main"][k] = "stolen"                                     # 主进程也挂了 worker 的规则
    assert "R3" in _kinds(check_r3(r)) and "R2" in _kinds(check_r2(r)), _fmt(check_r3(r) + check_r2(r))


def test_r4_goes_red(roles):
    S = by_role(roles)
    assert check_r4(S) == []                                    # 对照
    r = copy.deepcopy(S)
    k = next(k for k in r["main"] if k in r["inline"] and k[0] != FLASK_STATIC[0])
    r["inline"][k] = "renamed." + r["inline"][k]
    assert "R4" in _kinds(check_r4(r)) and any(k[0] in t for _, t in check_r4(r)), _fmt(check_r4(r))


def test_r5_goes_red(roles):
    S = by_role(roles)
    assert check_r5(S) == []                                    # 对照
    r = copy.deepcopy(S)
    gone = _one_relay(r["main"])[0].split("/<path", 1)[0]
    for k in [k for k in r["worker"] if _covers(gone, k[0])]:
        del r["worker"][k]                                      # 某个前缀下 worker 一条不剩
    assert any("307 过去就是 404" in t for _, t in check_r5(r)), _fmt(check_r5(r))
    r = copy.deepcopy(S)
    r["worker"][("/api/orphan", ("GET",))] = "orphan"           # worker 多一条没人重定向到的
    assert any("orphan" in t for _, t in check_r5(r)), _fmt(check_r5(r))


def test_r6_goes_red_and_the_parser_refuses_to_guess(roles):
    S = by_role(roles)
    text = read_workerbase()
    assert check_r6(S, text) == []                              # 对照
    front = parse_workerbase(text)
    assert len(front["prefix_always"]) == 2 and len(front["prefix_full"]) == len(RELAY_PREFIXES) - 2 \
        and len(front["exact_full"]) == len(RELAY_EXACT), front       # 数量从登记派生，不手抄
    # 前端清单少一个前缀 / 多一个精确端点：都必须红，并点名差在哪
    broken = text.replace("'/api/usage', ", "")
    assert broken != text, "变异没有落到位"
    bad = check_r6(S, broken)
    assert "R6" in _kinds(bad) and any("/api/usage" in t for _, t in bad), _fmt(bad)
    broken = text.replace("'/api/claude/provision'", "'/api/claude/provision', '/api/claude/extra'")
    bad = check_r6(S, broken)
    assert "R6" in _kinds(bad) and any("/api/claude/extra" in t for _, t in bad), _fmt(bad)
    # 解析器不猜：结构变了必须抛错，不许静默返回空集
    for broken, what in ((text.replace("PRE = PRE.concat([", "PRE = PRE.concatX(["), "concat"),
                         (text.replace("if (FULL) {", "if (FULL_) {"), "if (FULL)"),
                         (text.replace("EXACT = ['/api/claude/api_config'", "EXACTX = ['/api/claude/api_config'"), "EXACT")):
        assert broken != text, what
        with pytest.raises(AssertionError) as e:
            parse_workerbase(broken)
        assert "workerbase.js" in str(e.value), what
    # 后端多一条前缀而前端没跟：R6 红
    r = copy.deepcopy(S)
    r["main"][("/api/lanzi2/<path:sub>", RELAY_METHODS)] = "claude_worker_relay"
    bad = check_r6(r, text)
    assert "R6" in _kinds(bad) and any("lanzi2" in t for _, t in bad), _fmt(bad)


def test_r7_goes_red(roles):
    S = by_role(roles)
    H = {role: handlers(roles[role]) for role in ("main", "worker")}
    inv = load_inventory()
    assert check_r7(S, H, inv) == []                            # 对照
    bad_inv = copy.deepcopy(inv)
    bad_inv["main"][0][2] = "renamed_handler"
    assert "R7" in _kinds(check_r7(S, H, bad_inv)), _fmt(check_r7(S, H, bad_inv))
    bad_inv = copy.deepcopy(inv)
    bad_inv["worker"].pop()
    assert "R7" in _kinds(check_r7(S, H, bad_inv)), _fmt(check_r7(S, H, bad_inv))


def test_r8_goes_red(roles):
    rows = {role: roles[role]["url_map"] for role in ("main", "worker")}
    probes = {role: roles[role]["probes"] for role in ("main", "worker")}
    base = load_probe_baseline()
    skip = {r: dict(v) for r, v in RUN.PROBE_SKIP.items()}
    assert check_r8(rows, probes, base, skip) == []                    # 对照：原样不报
    p = next(iter(sorted(base["main"])))
    r = copy.deepcopy(probes)
    r["main"][p] = 500                                               # 一条接口的状态码变了
    bad = check_r8(rows, r, base, skip)
    assert "R8" in _kinds(bad) and any(p in t for _, t in bad), _fmt(bad)
    b = copy.deepcopy(base)
    del b["main"][p]                                                 # 基线少了一条
    assert any("探活清单与基线不符" in t for _, t in check_r8(rows, probes, b, skip))
    b = copy.deepcopy(base)
    b["main"]["/api/nowhere"] = 200                                  # 基线多了一条
    assert any("/api/nowhere" in t for _, t in check_r8(rows, probes, b, skip))
    s = copy.deepcopy(skip)
    s["main"]["/api/gone_long_ago"] = "过期的登记"                    # 例外对应的规则已经不在
    assert any("登记过期" in t and "/api/gone_long_ago" in t for _, t in check_r8(rows, probes, base, s))
    # 例外是真的例外：每条登记都对应一条现存规则，且探活结果里确实没有它
    for role in ("main", "worker"):
        assert set(skip[role]) <= derived_gets(rows[role]), role
        assert not (set(skip[role]) & set(probes[role])), "不探的接口被探了：%s" % (
            set(skip[role]) & set(probes[role]))


# =====================================================================
# 沙箱变异：真实进程里让契约的三处落点对不上
# =====================================================================

def _sandbox(workdir, name):
    """把 src/ 拷进沙箱（不含字节码缓存与 gitignored 的资源包密钥）。"""
    dst = workdir / name
    shutil.copytree(os.path.join(ROOT, "src"), str(dst / "src"),
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyd", "*.c",
                                                  "_fcpk_key.py"))
    assert RUN._inside(TEMP_ROOT, str(dst)), dst
    return dst


def _mutate(root, rel, old, new):
    """在沙箱副本里改一处；old 必须恰好出现一次，否则变异没有落到位。"""
    p = root / rel
    with open(str(p), encoding="utf-8-sig", newline="") as f:
        s = f.read()
    if "\r\n" in s:             # 源文件是 CRLF 时，多行的变异文本要跟着换行，否则对不上
        old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
    assert s.count(old) == 1, "%s 里 %r 出现 %d 次（应恰好 1 次）——变异没有落到位" % (rel, old, s.count(old))
    # 刚拷进沙箱的文件可能正被安全软件扫描（WinError 5）：带上界重试，不裸写一次就放弃。
    # 这里的副本是本用例自己的一份（每次 _sandbox 新拷）、不共享，所以还原不还原无所谓；
    # 传 original 只为「写不进去时不误记 POISONED」
    RUN.write_back(p, s.replace(old, new).encode("utf-8"), original=p.read_bytes())


def test_sandbox_adding_a_relay_prefix_in_the_backend_lights_up_r1_r5_r6(role_workdir, roles):
    """后端给重定向清单加一个前缀、前端没跟：R1（没登记）、R5（目标下 worker 没规则）、
    R6（前端没有这个前缀）三处同时红。期望值只从未变异的真实源码与登记来——这样红的
    原因才是「契约的三处落点对不上」。"""
    sb = _sandbox(role_workdir, "mut-relay-prefix")
    _mutate(sb, "src/server.py",
            '    @app.route("/api/harness", methods=_CW_METHODS)\n',
            '    @app.route("/api/vcs", methods=_CW_METHODS)\n'
            '    @app.route("/api/harness", methods=_CW_METHODS)\n')
    res = _run_mut("main", role_workdir, sb, "-relay-prefix")
    assert os.path.normcase(res["root"]) == os.path.normcase(os.path.realpath(str(sb)))
    r1 = check_r1({"main": rules(res), "inline": rules(roles["inline"])})
    assert "R1" in _kinds(r1) and any("/api/vcs" in t for _, t in r1), _fmt(r1)
    r5 = check_r5({"main": rules(res), "worker": rules(roles["worker"])})
    assert "R5" in _kinds(r5) and any("/api/vcs" in t for _, t in r5), _fmt(r5)
    r6 = check_r6({"main": rules(res)})
    assert "R6" in _kinds(r6) and any("/api/vcs" in t for _, t in r6), _fmt(r6)


def _run_mut(role, workdir, sb, tag):
    res = RUN.run(role, workdir, src_root=sb, tag=tag, probes=())
    _gate(res)
    return res


def test_a_write_back_that_fails_poisons_the_copy_and_later_runs_refuse_it(role_workdir, monkeypatch):
    """write_back / POISONED 的正反面。「之后的用例会被拦下」是以空结果为通过的那一半，
    必须拿一个已知该拦的坏样本证明它会拦（AGENTS.md：变异自检一律在沙箱副本上做）。"""
    import stat

    monkeypatch.setattr(RUN, "POISONED", set())            # 不动真实清单
    monkeypatch.setattr(RUN.subprocess, "run",
                        lambda *a, **k: pytest.fail("被污染的副本不该起子进程"))
    box = role_workdir / "poison-probe"
    box.mkdir()
    orig, mut = b"print('orig')\n", b"print('mut')\n"
    # ① 写得进去：什么都不记
    a = box / "ok.py"
    RUN.write_back(a, orig)
    RUN.write_back(a, mut, original=orig)
    RUN.write_back(a, orig)
    assert a.read_bytes() == orig and RUN.POISONED == set()
    # 只读 = 「正被别的程序占着」时那种 PermissionError
    b, c = box / "intact.py", box / "stuck.py"
    RUN.write_back(b, orig)
    RUN.write_back(c, mut)
    os.chmod(str(b), stat.S_IREAD)
    os.chmod(str(c), stat.S_IREAD)
    try:
        # ② 改写写不进去、文件没变：原样抛 PermissionError（只让本用例失败），不记
        with pytest.raises(PermissionError) as e:
            RUN.write_back(b, mut, original=orig, budget=0)
        assert not isinstance(e.value, RUN.RoleChildError)
        assert b.read_bytes() == orig and RUN.POISONED == set()
        # ③ 还原写不回去：文件留在改坏的状态 → 记进 POISONED，抛的是能认出来的那一种
        with pytest.raises(RUN.RoleChildError):
            RUN.write_back(c, orig, budget=0)
        assert c.read_bytes() == mut                       # 确实留在坏状态
        assert os.path.normcase(os.path.abspath(str(c))) in RUN.POISONED
        # 对照：没被污染的地方照常放行
        RUN.assert_not_poisoned(box / "elsewhere")
        # 之后从这份副本起子进程：拦在起进程之前
        with pytest.raises(RUN.RoleChildError) as e:
            RUN.run("main", role_workdir, src_root=box, probes=())
        assert "还原失败" in str(e.value) and os.path.normcase(str(c)) in os.path.normcase(str(e.value))
        # 给上级目录也算：坏文件落在它之下
        with pytest.raises(RUN.RoleChildError):
            RUN.assert_not_poisoned(role_workdir)
    finally:
        os.chmod(str(b), stat.S_IWRITE)
        os.chmod(str(c), stat.S_IWRITE)
    # ④ 写到一半失败（磁盘满之类的 OSError，不是「被占着」）：open 成功的那一刻文件已经被
    #    截空、落下两个字节——它就是坏状态，同样记进 POISONED
    d = box / "half.py"
    RUN.write_back(d, orig)
    real_open = open

    class HalfWriter(object):
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.f.close()

        def write(self, data):
            self.f.write(data[:2])
            raise OSError(28, "No space left on device")

    def half_open(p, mode="r", *a, **k):
        if "w" in mode and os.path.abspath(str(p)) == os.path.abspath(str(d)):
            return HalfWriter(real_open(p, mode, *a, **k))
        return real_open(p, mode, *a, **k)

    monkeypatch.setattr(RUN, "open", half_open, raising=False)     # 只换这一份模块里的 open
    try:
        with pytest.raises(AssertionError) as e:
            RUN.write_back(d, mut, original=orig)
        assert not isinstance(e.value, OSError), e.value           # 包成能认出来的那一种
        assert d.read_bytes() == b"pr"                              # 确实半截
        assert os.path.normcase(os.path.abspath(str(d))) in RUN.POISONED
        # 路径不存在（open 就没成功）：文件没被创建，原样抛、不记
        with pytest.raises(FileNotFoundError):
            RUN.write_back(box / "no-such-dir" / "x.py", mut, original=orig)
        assert not os.path.exists(str(box / "no-such-dir" / "x.py"))
        assert os.path.normcase(os.path.abspath(str(box / "no-such-dir" / "x.py"))) not in RUN.POISONED
    finally:
        monkeypatch.undo()


def test_the_poisoned_list_is_shared_by_every_copy_of_the_runner():
    """role_runner 被按路径加载成好几份模块对象（conftest 一份、每个 test_role_* 各一份）。
    还原失败的清单必须是进程级的同一份——各份各记各的，「毒」只认得出是哪一份记的：
    一个文件里的还原失败，另一个文件从同一份副本起子进程就查不到。"""
    here = os.path.join(ROOT, "tests", "helpers", "role_runner.py")
    twins = [RUN.load(here, "_rr_twin_%d" % n) for n in (1, 2)]
    assert twins[0] is not twins[1] and all(t is not RUN for t in twins)
    assert all(t.POISONED is RUN.POISONED for t in twins)
