# -*- coding: utf-8 -*-
"""角色化测试：在每个真实进程角色里跑真实入口，断言该角色的不变式。

设计：docs/设计历史/设计_角色化测试_2026-12-04.md。起因是 2026-12-03 的审计 P1——
``src/doc/doc_tools.py`` 属于主进程侧，却被 worker 的会话启动代码调用；积木 2.0 把
它对别的域的依赖改成查能力表之后，真实 worker 里永远查不到：文档环境注入失败、
内置技能不落位，而全量测试全绿。pytest 进程与真实进程有三点不同（挂载形态 /
能力表 / 启动入口），所以这里**只走真实入口**：每个角色起一个子进程
（tests/helpers/role_child.py），由它报回那个进程里的事实，本文件在父进程里比对。

四条原则：
1. 只走真实入口，不在 pytest 进程里清表重装来冒充角色。
2. 清单从声明推导：期望值的唯一来源是 ``registry.load_all(process=<角色>, strict=True)``，
   测试里不出现插件名、能力名的字面清单。
3. 隔离由被测进程自报：落盘位置与 expanduser("~") 都在沙箱内、都不在 C 盘；
   自报不齐或落在沙箱外，整组用例直接失败，不出结论。
4. 不往生产代码里加测试钩子：变异只在父进程的比对环节与沙箱副本里做。

**写盘的隔离**（AGENTS.md：未证明隔离生效，不得运行会写盘的验证）：子进程是测试
身份，锚点 / 数据目录 / 临时文件落工程 .temp\\。技能同步的落点走 expanduser、不受
那套机制管，所以父进程把 USERPROFILE 指进沙箱，并核对子进程自报的 expanduser("~")
与同步结果里的实际写入路径。对用户真实 ~/.claude/skills 的前后指纹在
tests/conftest.py（会话级）。

不变式编号（M = main、W = worker、I = inline、G = 跨角色）与设计稿第二节一致。
"""
import copy
import importlib.util
import os
import shutil
import textwrap

# AGENTS.md：起子进程的测试文件要在顶部显式设血缘标记（子进程以 tests/ 下的脚本
# 运行，本身已会被认作测试；这里是第二道）
os.environ.setdefault("FC_TEST_CHILD", "1")

import pytest  # noqa: E402


def _runner():
    """按路径加载共用的启动器（不依赖 pytest 的 import 模式；conftest.py 的夹具
    role_results 用的也是它）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("_role_runner_for_smoke",
                                                  os.path.join(here, "helpers", "role_runner.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


RUN = _runner()
ROOT, TEMP_ROOT, ROLES = RUN.ROOT, RUN.TEMP_ROOT, RUN.ROLES
PROBES, SELF_REPORTED, SETUP_REGISTERED = RUN.PROBES, RUN.SELF_REPORTED, RUN.SETUP_REGISTERED
# 「在沙箱内」的比对复用 test_backend_import_all.py 的 _inside——它已经带着「同前缀的
# 兄弟目录必须判在外」的反向自检，别再写一个。起子进程 / 核对自报在 role_runner.py。
_inside, check_self_report = RUN._inside, RUN.check_self_report
_run, _gate = RUN.run, RUN.gate


# ---------------------------------------------------------------------
# 期望值：只从声明推导
# ---------------------------------------------------------------------

def declared(role):
    """期望值的唯一来源。inline 是全集（process=None）。"""
    from src.core.registry import load_all
    return load_all(process=None if role == "inline" else role, strict=True)


def expected(role):
    ps = declared(role)
    caps, owners = set(), {}
    for p in ps:
        for m in p.provides:
            k = "%s/%s" % (p.capability_domain(), m)
            caps.add(k)
            owners[k] = p.name
    return {
        "plugins": {p.name for p in ps},
        "caps": caps,
        "owners": owners,
        "blueprints": [bp.name for p in ps for bp in p.all_blueprints()],
        # 每个插件的第一个声明蓝图：setup 里注册的例外必须排在它之前
        "first_of": {p.name: next((bp.name for bp in p.all_blueprints()), None) for p in ps},
    }


def main_side_caps():
    """只在主进程挂载的插件提供的能力（从全集声明推导，不手写名字）。"""
    return {"%s/%s" % (p.capability_domain(), m)
            for p in declared("inline") if p.process == "main" for m in p.provides}


def both_caps():
    """process="both" 的插件提供的能力：main 与 worker 能力表允许的全部交集。"""
    return {"%s/%s" % (p.capability_domain(), m)
            for p in declared("inline") if p.process == "both" for m in p.provides}


# ---------------------------------------------------------------------
# 比对（纯函数；变异用例直接拿它们验红）
# ---------------------------------------------------------------------

def check(res, exp, role):
    """子进程报上来的事实 vs 推导出的期望。返回 [(类别, 说明)]，空 = 全部成立。

    每条集合断言都是**恰好相等**——全集能冒充任何一个角色而不被「至少有」式的
    断言发现（这正是 conftest 全能力集夹具盖不住的那一类）。"""
    if res.get("aborted"):
        return [("aborted", "子进程中止：%s" % res["aborted"])]
    if res.get("crashed"):
        return [("crashed", "子进程崩溃：%s: %s" % tuple(res["crashed"]))]
    bad = []
    if not exp["plugins"] or not exp["caps"]:
        # 空转自检：期望是空集时「相等」恒成立，比对了也是白比
        bad.append(("empty-expectation",
                    "空转：角色 %s 推导出的期望是空的（插件 %d 个、能力 %d 项）——load_all 没有发现东西"
                    % (role, len(exp["plugins"]), len(exp["caps"]))))
    got = set(res.get("plugins") or [])
    if not got:                                                  # 任何角色都不可能一个插件都没挂
        bad.append(("empty-reported", "空转：%s 子进程报上来的已挂载插件是空的" % role))
    if got != exp["plugins"]:                                   # M1 / W1 / I1
        bad.append(("plugins", "%s 已挂载插件集合不符：缺 %s；多 %s" % (
            role, sorted(exp["plugins"] - got), sorted(got - exp["plugins"]))))
    gotc = set(res.get("caps") or [])
    if not gotc:
        bad.append(("empty-reported", "空转：%s 子进程报上来的能力表是空的" % role))
    if gotc != exp["caps"]:                                     # M2 / W2 / I2
        bad.append(("caps", "%s 能力表不符：缺 %s；多 %s" % (
            role, sorted(exp["caps"] - gotc), sorted(gotc - exp["caps"]))))
    owners = res.get("owners") or {}
    for k in sorted(exp["caps"] & gotc):
        if owners.get(k) != exp["owners"][k]:
            bad.append(("owner", "%s 能力 %s 的提供方不符：声明是 %s，实际是 %s" % (
                role, k, exp["owners"][k], owners.get(k))))
    if res.get("load_errors"):                                  # M3
        bad.append(("load-errors", "%s 启动时有插件加载错误（坏域被隔离跳过，界面会少一块功能）：%s"
                    % (role, res["load_errors"])))
    return bad


def check_no_main_side_caps(res, main_side):
    """W6：主进程侧的能力在这个进程里查不到。P1 的错误方向正是「以为查得到」——
    一个在 worker 里查得到主进程侧能力的表，说明隔离没生效，比缺一项更危险。"""
    leak = sorted(main_side & set(res.get("caps") or []))
    return [("leak", "worker 里查得到主进程侧的能力：%s" % leak)] if leak else []


def check_union(caps_by_role, full):
    """G1：各角色的能力表取并集 == 全集（没有哪个能力在所有角色里都查不到）。"""
    union = set()
    for v in caps_by_role:
        union |= set(v)
    if union != set(full):
        return [("union", "各角色能力表的并集 != 全集：缺 %s；多 %s" % (
            sorted(set(full) - union), sorted(union - set(full))))]
    return []


def _is_subsequence(want, got):
    """want 是否按顺序出现在 got 里（不缺项、顺序一致；中间允许夹别的）。"""
    pos = 0
    for w in want:
        while pos < len(got) and got[pos] != w:
            pos += 1
        if pos >= len(got):
            return False
        pos += 1
    return True


def check_blueprints(res, exp):
    """M6 / W3：声明是实际挂载序的子序列；多出来的只能是登记在册的例外，且每个
    例外排在它所属插件的第一个声明蓝图之前（register 的顺序是 setup → 挂蓝图）。"""
    bad = []
    got = list(res.get("blueprints") or [])
    want = exp["blueprints"]
    if not _is_subsequence(want, got):
        bad.append(("blueprints", "声明的蓝图没有按顺序出现在实际挂载序里：缺 %s；实际顺序 %s"
                    % ([w for w in want if w not in got], got)))
    extra = {g for g in got if g not in want}
    unknown = extra - set(SETUP_REGISTERED)
    if unknown:
        bad.append(("blueprints", "实际挂载比声明多出来、且没有登记的蓝图：%s（登记在册的例外只有 %s）"
                    "——再冒出一个 setup 里注册的蓝图时这里必须红，由人决定补进声明还是登记成新的例外"
                    % (sorted(unknown), sorted(SETUP_REGISTERED))))
    for name, owner in SETUP_REGISTERED.items():
        if owner not in exp["plugins"]:
            continue                      # 这个角色不挂该插件，例外自然不该在
        if name not in got:
            bad.append(("blueprints", "登记在册的例外 %s 没有挂上（它的插件 %s 已挂载）" % (name, owner)))
        elif exp["first_of"].get(owner) in got and got.index(name) > got.index(exp["first_of"][owner]):
            bad.append(("blueprints", "例外 %s 应排在它所属插件 %s 的第一个声明蓝图 %s 之前：%s"
                        % (name, owner, exp["first_of"][owner], got)))
    return bad


def check_w5(w5, root=TEMP_ROOT):
    """W5：会话启动时对 doc_tools 的那一串调用都成功——P1 的故障面。返回
    [(类别, 说明)]，空 = 全部成立。类别按调用分：sync / token / build-env。

    这一组断言的对象是「没出事」（没抛、没有错误项），所以要由反向用例证明它会报：
    test_w5_check_goes_red（比对环节）与沙箱里回退 P1 的那一条（真实进程）。"""
    from src.doc import doc_tools as dt

    if w5 is None:               # 空字典不算「没报」：它每一项都会报，见 test_w5_check_goes_red
        return [("missing", "子进程没有报 w5（这个角色不走那一串调用，或者启动器漏了）")]
    bad = []
    sync = w5.get("sync") or {}
    if sync.get("crashed"):
        bad.append(("sync", "sync_skills 抛了：%s" % sync["crashed"]))
    else:
        target = sync.get("target")
        if not target or not _inside(root, target):
            bad.append(("sync", "sync_skills 的落点不在沙箱 %s 内：%r" % (root, target)))
        if sync.get("errors"):
            bad.append(("sync", "有技能没落位（errors）：%s" % sync["errors"]))
        # 落点是空的，所以每个内置技能都该是首次同步：集合从 BUILTIN_SKILLS 推导，不手写
        want = set(dt.BUILTIN_SKILLS)
        if not want:
            bad.append(("sync", "空转：doc_tools.BUILTIN_SKILLS 是空的"))
        paths = sync.get("paths") or {}
        if set(paths) != want:
            bad.append(("sync", "报了落位路径的技能集合不符：缺 %s；多 %s"
                        % (sorted(want - set(paths)), sorted(set(paths) - want))))
        if set(sync.get("synced") or []) != want:
            bad.append(("sync", "落点是空的、却没有全部首次同步：synced=%s updated=%s skipped=%s "
                                "conflicts=%s local_modified=%s disabled=%s"
                        % (sync.get("synced"), sync.get("updated"), sync.get("skipped"),
                           sync.get("conflicts"), sync.get("local_modified"),
                           sync.get("disabled"))))
        for name, dst in sorted(paths.items()):
            if not dst or not _inside(root, dst):
                bad.append(("sync", "技能 %s 的落点不在沙箱 %s 内：%r" % (name, root, dst)))
    if w5.get("token_crashed") or not w5.get("token_len"):
        bad.append(("token", "register_token 没拿到令牌：%r"
                    % (w5.get("token_crashed") or w5.get("token_len"),)))
    if w5.get("build_env_crashed"):
        # 会话启动时这一步抛了，日志里就是「文档运行时的环境注入失败」
        bad.append(("build-env", "build_env 抛了：%s" % w5["build_env_crashed"]))
    elif "FC_DOC_TOKEN" not in (w5.get("env_keys") or []):
        bad.append(("build-env", "build_env 的结果里没有 FC_DOC_TOKEN：%r" % (w5.get("env_keys"),)))
    return bad


@pytest.fixture()
def workdir(role_workdir):
    """落盘根（会话级，见 conftest.py 的 role_workdir）：沙箱内、与 pytest 的
    tmp_<进程号> 平级——原因写在 role_runner.make_workdir。"""
    return role_workdir


@pytest.fixture()
def roles(role_results):
    """三个角色各一次的子进程报告（会话级，见 conftest.py 的 role_results）。"""
    return role_results


def _kinds(bad):
    return {k for k, _ in bad}


def _fmt(bad):
    return "\n".join("[%s] %s" % b for b in bad)


# =====================================================================
# 不变式
# =====================================================================

def test_inside_is_a_real_comparison():
    """比对函数先证明它会报「不同」（AGENTS.md 铁律 3）——同前缀的兄弟目录必须判在外。"""
    assert _inside(ROOT, os.path.join(ROOT, "x", "y"))
    for outside in (os.path.abspath(ROOT) + "-evil",
                    os.path.join(ROOT + ".temp-sibling", "x"),
                    os.path.join(os.path.dirname(ROOT), "elsewhere")):
        assert not _inside(ROOT, outside), outside
    assert _inside(TEMP_ROOT, os.path.join(TEMP_ROOT, "a", "b"))
    assert not _inside(TEMP_ROOT, TEMP_ROOT + "-sibling")
    assert not _inside(TEMP_ROOT, os.path.dirname(TEMP_ROOT.rstrip("\\/")))


def test_children_report_isolation_and_it_really_is_in_the_sandbox(roles):
    for role in ROLES:
        bad = check_self_report(roles[role])
        assert bad == [], "%s：%s" % (role, "；".join(bad))
        # 对照：同一个自报把一项指到沙箱外的兄弟目录，必须判「在外」
        for key in SELF_REPORTED:
            r = copy.deepcopy(roles[role])
            r[key] = os.path.join(TEMP_ROOT + "-sibling", "x")
            assert any(key in b for b in check_self_report(r)), (role, key)


def test_children_started_from_the_real_source_in_the_right_form(roles):
    for role in ROLES:
        res = roles[role]
        assert os.path.normcase(res["root"]) == os.path.normcase(os.path.realpath(ROOT)), res["root"]
        # 入口走完这个标记必须仍然没被设过：被设了 = 环境里有残留，或者入口把自己
        # 当成了真应用实例（自动登录 / 代理自启 / 机器人互踢都在这个门内）
        assert res.get("app_boot") in (None, ""), (role, res.get("app_boot"))
    assert roles["main"]["offload"] is True, "main 子进程应跑在 offload 形态（没摘掉 CLAUDE_INLINE？）"
    assert roles["inline"]["offload"] is False, "inline 子进程应跑在单进程形态"


@pytest.mark.parametrize("role", ROLES)
def test_role_mounts_exactly_what_it_declares(roles, role):
    """M1/M2/M3、W1/W2、I1/I2：已挂载插件集合、能力表的键集合与每个键的提供方，
    都恰好等于声明；启动时没有坏域被跳过。"""
    exp = expected(role)
    bad = check(roles[role], exp, role)
    assert bad == [], _fmt(bad)


def test_main_imports_no_worker_only_module(roles):
    """M4：导入 src.server 不得连带导入 proxy / harness / lanzi 的 worker 专属模块。
    蓝图没挂只说明「没注册」，不代表「没加载」——这里看的是 sys.modules。"""
    assert roles["main"]["worker_only_dragged"] == [], (
        "导入 src.server 把 worker 专属模块拖进了主进程：%s" % roles["main"]["worker_only_dragged"])


@pytest.mark.parametrize("role", ROLES)
def test_blueprints_follow_the_declaration(roles, role):
    """M6 / W3：声明是实际挂载序的子序列；多出来的只能是登记在册的例外。"""
    bad = check_blueprints(roles[role], expected(role))
    assert bad == [], _fmt(bad)


def test_worker_mounts_exactly_the_declared_blueprints_in_order(roles):
    """worker 没有 setup 注册的例外：实际顺序恰好等于声明顺序（不缺、不多、不乱）。"""
    assert roles["worker"]["blueprints"] == expected("worker")["blueprints"], (
        roles["worker"]["blueprints"], expected("worker")["blueprints"])


@pytest.mark.parametrize("role", [r for r in ROLES if PROBES[r]])
def test_read_only_endpoints_answer_200(roles, role):
    """M5 / W4：test client 探活。抓「路由没挂上、处理函数导入期就抛、蓝图整体缺失」。"""
    res = roles[role]
    rules = set(res["rules"])
    for path in PROBES[role]:
        assert path in rules, "探活路径 %s 不在 %s 的 url_map 里——是清单写错了，不是接口没了" % (path, role)
        got = res["probes"].get(path)
        assert got == 200, "%s GET %s → %r" % (role, path, got)


def test_worker_cannot_see_main_side_capabilities(roles):
    """W6：主进程侧的能力在 worker 里查不到。"""
    side = main_side_caps()
    assert side, "空转：没有从全集推导出任何主进程侧能力"
    # 对照：这份清单拿到 main 的结果上必须全部命中（证明不是空集比空集）
    assert side <= set(roles["main"]["caps"]), sorted(side - set(roles["main"]["caps"]))
    bad = check_no_main_side_caps(roles["worker"], side)
    assert bad == [], _fmt(bad)


@pytest.mark.parametrize("role", ["main", "worker"])
def test_session_start_doc_calls_succeed(roles, role):
    """W5：真实进程里，会话启动时对 doc_tools 的那一串调用都成功——P1 的故障面。
    main 与 worker 各验各的：P1 的形态是同一段代码只在 worker 里失败。"""
    bad = check_w5(roles[role].get("w5"))
    assert bad == [], "%s：%s" % (role, _fmt(bad))


def test_every_capability_is_reachable_in_some_role(roles):
    """G1：main 与 worker 的能力表取并集 == 全集。"""
    bad = check_union([roles["main"]["caps"], roles["worker"]["caps"]], roles["inline"]["caps"])
    assert bad == [], _fmt(bad)


def test_both_role_plugins_are_mounted_in_both_roles(roles):
    """G2。"""
    both = {p.name for p in declared("inline") if p.process == "both"}
    assert both, "空转：没有任何 process=\"both\" 的插件"
    for name in sorted(both):
        assert name in roles["main"]["plugins"], "main 里没有 %s" % name
        assert name in roles["worker"]["plugins"], "worker 里没有 %s" % name


def test_main_and_worker_capability_tables_do_not_overlap(roles):
    """G3：交集必须恰好是 both 插件提供的能力（当前两者都不提供 → 空集）。"""
    inter = set(roles["main"]["caps"]) & set(roles["worker"]["caps"])
    assert inter == both_caps(), sorted(inter - both_caps()) or sorted(both_caps() - inter)


# =====================================================================
# 反向自检：每一类都要有一个已知该报的坏样本证明它会报
# =====================================================================

def test_check_goes_red_on_a_dropped_or_extra_capability(roles):
    r = copy.deepcopy(roles["main"])
    r["caps"].remove(sorted(r["caps"])[0])
    assert "caps" in _kinds(check(r, expected("main"), "main"))
    r = copy.deepcopy(roles["main"])
    r["caps"].append("nowhere/nothing")
    assert "caps" in _kinds(check(r, expected("main"), "main"))


def test_check_goes_red_on_a_wrong_owner(roles):
    r = copy.deepcopy(roles["main"])
    k = sorted(r["caps"])[0]
    r["owners"][k] = "someone-else"
    bad = check(r, expected("main"), "main")
    assert "owner" in _kinds(bad) and any(k in t for _, t in bad), bad


def test_check_goes_red_when_the_full_set_passes_as_worker(roles):
    """全集能冒充任何一个角色而不被「至少有」式的断言发现——所以每条都是恰好相等。"""
    bad = check(roles["inline"], expected("worker"), "worker")
    assert _kinds(bad) >= {"plugins", "caps"}, bad
    assert check_no_main_side_caps(roles["inline"], main_side_caps()), "inline 里本就有主进程侧能力，必须报"


def test_check_goes_red_on_a_load_error(roles):
    r = copy.deepcopy(roles["main"])
    r["load_errors"] = ["[plugin] 加载 src.x.plugin 失败: boom"]
    assert "load-errors" in _kinds(check(r, expected("main"), "main"))


def test_check_goes_red_on_empty_sets(roles):
    """期望与报上来的都是空集时，「相等」恒成立——必须由空转自检报出来。"""
    r = copy.deepcopy(roles["main"])
    r.update(plugins=[], caps=[], owners={})
    exp = expected("main")
    exp.update(plugins=set(), caps=set(), owners={})
    assert _kinds(check(r, exp, "main")) >= {"empty-expectation", "empty-reported"}


def test_check_goes_red_on_a_crashed_or_aborted_child(roles):
    r = copy.deepcopy(roles["main"])
    r["crashed"] = ["ImportError", "boom"]
    assert _kinds(check(r, expected("main"), "main")) == {"crashed"}
    r = copy.deepcopy(roles["main"])
    r["aborted"] = "非测试身份——未导入任何业务模块"
    assert _kinds(check(r, expected("main"), "main")) == {"aborted"}


def test_blueprint_check_goes_red(roles):
    exp = expected("worker")
    assert check_blueprints(roles["worker"], exp) == []          # 对照：原样不报
    r = copy.deepcopy(roles["worker"])
    r["blueprints"] = list(reversed(r["blueprints"]))
    assert "blueprints" in _kinds(check_blueprints(r, exp)), r["blueprints"]
    r = copy.deepcopy(roles["worker"])
    r["blueprints"] = list(r["blueprints"]) + ["sneaky"]         # 没登记的 setup 蓝图
    bad = check_blueprints(r, exp)
    assert "blueprints" in _kinds(bad) and any("sneaky" in t for _, t in bad), bad
    # main：例外的顺序被颠倒（声明先挂、setup 后跑）
    r = copy.deepcopy(roles["main"])
    for name in SETUP_REGISTERED:
        if name in r["blueprints"]:
            i = r["blueprints"].index(name)
            r["blueprints"].insert(len(r["blueprints"]), r["blueprints"].pop(i))
    assert "blueprints" in _kinds(check_blueprints(r, expected("main"))), r["blueprints"]


def test_union_check_goes_red(roles):
    full = roles["inline"]["caps"]
    assert check_union([roles["main"]["caps"], roles["worker"]["caps"]], full) == []   # 对照
    bad = check_union([roles["main"]["caps"]], full)
    assert "union" in _kinds(bad), bad


def test_w5_check_goes_red(roles):
    """W5 断言的是「没出事」——每一类都要有一个已知该报的坏样本证明它会报。"""
    from src.doc import doc_tools as dt

    assert len(dt.BUILTIN_SKILLS) >= 2, "空转：内置技能不足两个，下面「删掉一个」的样本不成立"
    for role in ("main", "worker"):
        good = roles[role]["w5"]
        assert check_w5(good) == [], _fmt(check_w5(good))                # 对照：原样不报
        one = sorted(good["sync"]["synced"])[0]

        def red(**change):
            r = copy.deepcopy(good)
            r.update(change)
            return _kinds(check_w5(r))

        assert red(sync={"crashed": "SyncRefused: 测试进程没有指定落点"}) == {"sync"}
        r = copy.deepcopy(good)
        r["sync"]["errors"][one] = "技能仓库不可用（harness 域未安装），无处落技能"
        assert _kinds(check_w5(r)) == {"sync"}, _fmt(check_w5(r))
        r = copy.deepcopy(good)                                       # 一个技能没落位
        r["sync"]["synced"].remove(one)
        del r["sync"]["paths"][one]
        assert _kinds(check_w5(r)) == {"sync"}, _fmt(check_w5(r))
        r = copy.deepcopy(good)                                       # 落点跑到沙箱外
        r["sync"]["paths"][one] = os.path.join(TEMP_ROOT + "-sibling", one)
        assert _kinds(check_w5(r)) == {"sync"}, _fmt(check_w5(r))
        r = copy.deepcopy(good)
        r["sync"]["target"] = os.path.join(TEMP_ROOT + "-sibling", "skills")
        assert _kinds(check_w5(r)) == {"sync"}, _fmt(check_w5(r))
        assert red(build_env_crashed="RuntimeError: 离线资源的落点算不出来") == {"build-env"}
        assert red(env_keys=["PATH"]) == {"build-env"}
        assert red(token_crashed="RuntimeError: boom") == {"token"}
        assert red(token_len=0) == {"token"}
    # 子进程什么都没报：不能读成「干净」
    assert _kinds(check_w5({})) == {"sync", "token", "build-env"}
    assert _kinds(check_w5(None)) == {"missing"}


def test_self_report_check_goes_red(roles):
    """隔离自报的比对（role_runner.check_self_report）：没认出测试身份、没自报、落在沙箱外、
    落在 C 盘、家目录不是启动器指的那个——五种都必须报。「自报通过」是其余一切结论的
    前提，它自己先得会红。"""
    good = roles["main"]
    assert check_self_report(good) == []                           # 对照

    def red(**change):
        return check_self_report(dict(good, **change))

    assert any("没有认出测试身份" in t for t in red(isolated=False))
    for k in SELF_REPORTED:
        assert any(("没有自报 %s" % k) in t for t in red(**{k: ""})), k
        outside = os.path.join(os.path.dirname(ROOT), "fc-probe-sibling", "x")   # 工程根的兄弟目录
        assert any(k in t and "不在沙箱" in t for t in red(**{k: outside})), k
    # 对照：沙箱根之下再深再浅都不报（上一行不是「路径长得不一样就报」）
    assert check_self_report(dict(good, data_dir=os.path.join(good["data_dir"], "..", "..", "x"))) == []
    # 沙箱根自己指到 C 盘：路径「在根内」也照样报
    c = check_self_report(dict(good, data_dir="C:\\fc-probe\\data", tmpdir="C:\\fc-probe\\tmp"), root="C:\\fc-probe")
    assert {k for k in SELF_REPORTED if any(k in t and "C 盘" in t for t in c)} >= {"data_dir", "tmpdir"}, c
    # 数据目录不是自己的沙箱：沿用了别的进程的（在沙箱根内，所以上一类检查放过了它）
    parent = os.environ.get("FC_STATE_DIR", "")
    assert parent and os.path.basename(parent) != "fc_test_state_%s" % good["pid"]
    bad = red(state_dir=parent, pid=good["pid"] + 1)
    assert any("不是本进程自己的沙箱" in t for t in bad), bad
    # 家目录不是启动器指给它的那个：换到沙箱里另一个目录——在沙箱根内、也不在 C 盘，
    # 上面几类检查都放得过它
    elsewhere = os.path.join(os.path.dirname(good["user_home"]), "home-somewhere-else")
    bad = red(user_home=elsewhere)
    assert any("user_home 不是启动器指给它的家目录" in t for t in bad), bad
    assert not any("不在沙箱" in t or "C 盘" in t for t in bad)      # 确实只有新加的这一条报
    # 对照：写法不同、指的是同一个地方（多绕一层再回来）不报
    assert check_self_report(dict(good, user_home=os.path.join(good["user_home"], "sub", ".."))) == []
    # 对照：同一个比对在真实报告上、同一组键一个都不报
    assert check_self_report(dict(good)) == []


def test_each_child_has_its_own_sandbox(roles):
    """三个角色的子进程各用各的数据目录（fc_test_state_<自己的进程号>），谁也不沿用
    pytest 父进程的。app_state 的测试隔离对「已设的 FC_STATE_DIR」尊重不改——启动器不
    剥掉它，子进程一继承就和父进程、和彼此共用一份 config 与缓存。"""
    parent = os.environ.get("FC_STATE_DIR", "")
    seen = set()
    for role in ROLES:
        res = roles[role]
        own = "fc_test_state_%d" % res["pid"]
        got = os.path.basename(os.path.normpath(res["state_dir"]))
        assert got == own, (role, got, own)
        assert os.path.normcase(res["state_dir"]) != os.path.normcase(parent), (role, "与父进程共用")
        assert res["state_dir"] not in seen, (role, "与别的角色共用")
        seen.add(res["state_dir"])
    assert not any(os.path.isdir(os.path.join(TEMP_ROOT, "fc_test_state_%d" % roles[r]["pid"]))
                   for r in ROLES), "子进程退出后自己的沙箱没清"


# ---------------------------------------------------------------------
# 外部命令闸门：以空结果（blocked == []）为通过的检查，先证明它会报
# ---------------------------------------------------------------------

def test_no_external_command_ran_and_the_gate_proved_itself(roles):
    """三个角色的子进程都没拉起外部命令、都没联网——且这两个「没有」是闸门自检通过
    之后的结论。自检在装好后与行为阶段之后各做一次：拿明知该拦的假命令 / 假解析把
    每个入口试一遍（见 role_child._gate_selftest）。第一版闸门有一处写错，命令全被拒
    却一条没记、每个子进程都自报 blocked=[]——那时的全绿是假的。"""
    for role in ROLES:
        res = roles[role]
        assert res["gate_selftest"] == {"before": [], "after": []}, (role, res["gate_selftest"])
        assert res["blocked"] == [], (role, res["blocked"])
        assert res["net_blocked"] == [], (role, res["net_blocked"])
    assert RUN.check_external_registry(roles) == [], RUN.check_external_registry(roles)


def test_external_command_registry_goes_red_on_stale_entries(roles):
    """KNOWN_EXTERNAL 不许过期：整轮没人尝试的键要报；什么报告都没有时更要报。
    （NO_EXEC 不做过期检查——装了内置 bili 运行时的机器上入口期不查 node，整轮没人查是
    正常的；见 role_runner.check_external_registry。）"""
    assert RUN.check_external_registry(roles) == []                 # 对照
    assert RUN.check_external_registry({}) != []                     # 空结果不能读成「登记都有效」
    rc = RUN._CHILD_MOD
    saved_k = dict(rc.KNOWN_EXTERNAL)
    try:
        rc.KNOWN_EXTERNAL["fc never"] = "假登记"
        bad = RUN.check_external_registry(roles)
        assert len(bad) == 1 and "fc never" in bad[0], bad           # 多登记一条：没人尝试过
    finally:
        rc.KNOWN_EXTERNAL.clear()
        rc.KNOWN_EXTERNAL.update(saved_k)
    gone = {r: dict(res, denied_known=[]) for r, res in roles.items()}   # 那条命令不再发生
    assert len(RUN.check_external_registry(gone)) == len(saved_k)


def test_gate_goes_red_when_the_external_command_gate_is_off_or_unreported(roles):
    """闸门自检没跑完 / 自检不过 / 拦到了没登记的命令 / 根本没自报——四种都必须让
    依赖这份报告的用例全部失败（role_runner.gate）。"""
    good = roles["main"]
    _gate(dict(good))                                        # 对照：原样通过

    def red(**change):
        r = copy.deepcopy(good)
        r.update(change)
        with pytest.raises(AssertionError) as e:
            _gate(r)
        return str(e.value)

    assert "fc-gate-selftest 被放行" in red(gate_selftest={
        "before": [], "after": ["Popen 闸门不在位：fc-gate-selftest 被放行了"]})
    assert "自检没有跑完" in red(gate_selftest={"before": []})
    assert "fc-should-be-blocked" in red(blocked=[
        ["Popen", "fc-should-be-blocked --x", "探活（探活 /api/x）｜worker_app.py:1 build_app"]])
    assert "没有自报 blocked" in red(blocked=None)
    # 网络闸门同理：拦到了 / 根本没自报，都要让依赖这份报告的用例全部失败
    assert "想联网" in red(net_blocked=[
        ["socket.getaddrinfo", "fc-should-not-resolve.invalid",
         "探活（探活 /api/update_server/status）｜update_server.py:1 _lan_ip"]])
    assert "没有真连" in red(net_blocked=[
        ["socket.connect", "('8.8.8.8', 80)", "入口｜update_server.py:1 _lan_ip"]])
    assert "没有自报 net_blocked" in red(net_blocked=None)
    # 工具目录闸门同理（role_child._install_tool_dir_gate）：拦到了 / 根本没自报 / res 域
    # 挂上了闸门却没装上，都要让依赖这份报告的用例全部失败——清单为空只有在闸门确实
    # 在位时才是结论
    assert "想往沙箱之外的工具目录补放文件" in red(tool_dir_blocked=[
        ["libreoffice", r"D:\x\offline_runtime\libreoffice", "W5｜doc_tools.py:508 build_env"]])
    assert "没有真写" in red(tool_dir_blocked=[
        ["libreoffice", r"D:\x\offline_runtime\libreoffice", "W5｜doc_tools.py:508 build_env"]])
    assert "没有自报 tool_dir_blocked" in red(tool_dir_blocked=None)
    assert "却没有装上" in red(tool_dir_gate=False)
    # 对照：res 域不在（第 4 层移走一个域的用例）时这道闸门装不上是正常的，不该报
    r = copy.deepcopy(good)
    r["tool_dir_gate"] = False
    r["caps"] = [c for c in (r.get("caps") or []) if not c.startswith("res/")]
    _gate(r)
    # 入口之后的步骤（探活 / W5 / 行为触发）抛了：入口是否成立与它无关，但「后面的
    # 也走完了」的结论一律不出——不能读成「入口正常走完」
    assert "入口之后的「W5」一步抛了" in red(after_entry_error=["W5", "ImportError", "No module named 'src.doc'"])
    assert "入口之后的「行为触发」一步抛了" in red(
        after_entry_error=["行为触发", "TypeError", "boom"])
    assert "入口之后的「探活」一步抛了：RuntimeError: boom" in red(
        after_entry_error=["探活", "RuntimeError", "boom"])            # 报文点名那一步与异常
    # gate 实际消费的三个键，缺哪个都红。逐个 pop 逐个验——连着 pop 的话只有排在前面
    # 的那个真被验到，后面的键 gate 读不读都看不出来
    for k in ("gate_selftest", "blocked", "net_blocked", "tool_dir_blocked"):
        r = copy.deepcopy(good)
        r.pop(k, None)
        with pytest.raises(AssertionError) as e:
            _gate(r)
        assert "没有自报" in str(e.value), (k, str(e.value))


def test_the_w5_switch_is_off_by_default_and_strips_a_stale_one(roles):
    """FC_ROLE_NO_W5 是第 4 层专用的开关（移走一个域的子进程不验 W5）。默认路径必须
    剥掉它——父进程环境里残留的开关不能让某一轮悄悄跳过 W5；显式关掉时它才在。
    「默认没关」的证据是默认路径起的子进程确实报了 w5。开关在真实子进程里是否
    生效，由 tests/test_role_degrade.py 验（那里有显式关掉它起的子进程）。"""
    home = os.path.join(TEMP_ROOT, "w5-switch-%d" % os.getpid())
    os.makedirs(home, exist_ok=True)
    try:
        assert "FC_ROLE_NO_W5" not in RUN.child_env(home, "main", None)
        assert RUN.child_env(home, "main", None, w5=False)["FC_ROLE_NO_W5"] == "1"
        saved = os.environ.get("FC_ROLE_NO_W5")
        try:                                  # 父进程环境里残留着开关：默认路径照样剥掉
            os.environ["FC_ROLE_NO_W5"] = "1"
            assert "FC_ROLE_NO_W5" not in RUN.child_env(home, "main", None)
        finally:
            if saved is None:
                os.environ.pop("FC_ROLE_NO_W5", None)
            else:
                os.environ["FC_ROLE_NO_W5"] = saved
        for role in ("main", "worker"):
            assert isinstance(roles[role].get("w5"), dict), (role, roles[role].get("w5"))
    finally:
        shutil.rmtree(home, ignore_errors=True)


def _sandbox(workdir, name):
    """把 src/ 与 skills/ 拷进沙箱（不含字节码缓存与 gitignored 的资源包密钥）。

    skills/ 是内置技能的源目录：W5 的同步读它（只读）。副本里没有的话同步会因
    「内置技能目录不存在」而失败——那就不是变异造成的，归因就错了。"""
    dst = workdir / name
    for d in ("src", "skills"):
        shutil.copytree(os.path.join(ROOT, d), str(dst / d),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyd", "*.c",
                                                      "_fcpk_key.py"))
    assert _inside(TEMP_ROOT, str(dst)), dst
    return dst


def _mutate(root, rel, old, new):
    """在沙箱副本里改一处；old 必须恰好出现一次，否则变异没有落到位。"""
    p = root / rel
    with open(str(p), encoding="utf-8-sig", newline="") as f:
        s = f.read()
    if "\r\n" in s:             # 源文件是 CRLF 时，多行的变异文本要跟着换行，否则对不上
        old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
    assert s.count(old) == 1, "%s 里 %r 出现 %d 次（应恰好 1 次）——变异没有落到位" % (rel, old, s.count(old))
    # 刚拷进沙箱的文件可能正被安全软件扫描：带上界重试（这里的副本是本用例自己的一份，不共享）
    RUN.write_back(p, s.replace(old, new).encode("utf-8"), original=p.read_bytes())


def test_sandbox_turning_doc_into_a_worker_plugin_lights_up_both_roles(workdir, roles):
    """最接近 P1 的复现：一个模块被挪到另一个进程角色之后，两个角色的事实都必须红。
    期望值只从未变异的真实源码算——这样红的原因才是「声明与挂载不一致」。"""
    sb = _sandbox(workdir, "mut-doc-role")
    _mutate(sb, "src/doc/plugin.py", 'process="main"', 'process="worker"')
    res_main = _run("main", workdir, src_root=sb, tag="-doc-role", probes=())
    res_worker = _run("worker", workdir, src_root=sb, tag="-doc-role", probes=())
    _gate(res_main)
    _gate(res_worker)
    assert os.path.normcase(res_main["root"]) == os.path.normcase(os.path.realpath(str(sb)))
    bad_main = check(res_main, expected("main"), "main")
    bad_worker = check(res_worker, expected("worker"), "worker")
    assert _kinds(bad_main) >= {"plugins", "caps"}, _fmt(bad_main)          # main 少了 doc
    assert _kinds(bad_worker) >= {"plugins", "caps"}, _fmt(bad_worker)      # worker 多了 doc
    # 对照：同一份比对拿到没变异的结果上是干净的
    assert check(roles["main"], expected("main"), "main") == []
    assert check(roles["worker"], expected("worker"), "worker") == []


def test_sandbox_dropping_a_provided_module_lights_up_worker_and_the_union(workdir, roles):
    """从 harness 的 provides 里删掉 session：worker 的能力表缺一项（W2），
    各角色的并集不再是全集（G1）。"""
    sb = _sandbox(workdir, "mut-harness-provides")
    _mutate(sb, "src/harness/plugin.py",
            'provides=("consts", "lifecycle", "session", "subagent_watch")',
            'provides=("consts", "lifecycle", "subagent_watch")')
    res = _run("worker", workdir, src_root=sb, tag="-harness-provides", probes=())
    _gate(res)
    assert os.path.normcase(res["root"]) == os.path.normcase(os.path.realpath(str(sb)))
    bad = check(res, expected("worker"), "worker")
    assert "caps" in _kinds(bad) and not (_kinds(bad) - {"caps"}), _fmt(bad)
    assert "union" in _kinds(check_union([roles["main"]["caps"], res["caps"]],
                                         roles["inline"]["caps"]))


def test_sandbox_an_entry_that_launches_a_command_is_caught_by_the_gate(workdir, roles):
    """真实入口里冒出一条外部命令：闸门拦下（没有真跑）、gate 失败、报文指到代码行。

    证明闸门在真实入口的调用路径上有效——不只是对自己造的假命令有效。变异常量
    fc-should-be-blocked 哪个盘上都没有：闸门万一失效，Popen 报「找不到文件」，不会
    执行任何东西。命令包在 try/except 里：真实代码里拉起外部命令的地方几乎都这么包着
    （所以才会一直没人发现），入口不崩、blocked 非空，才是要验的那条路。"""
    sb = _sandbox(workdir, "mut-external-cmd")
    _mutate(sb, "src/worker_app.py",
            '    app = Flask(__name__)\n    # 二期（用户拍板「proxy 搬 worker 做掉，配置不常动」）：Claude proxy\n',
            '    app = Flask(__name__)\n'
            '    import subprocess as _sp\n'
            '    try:\n'
            '        _sp.run(["fc-should-be-blocked", "--x"])\n'
            '    except Exception:\n'
            '        pass\n'
            '    # 二期（用户拍板「proxy 搬 worker 做掉，配置不常动」）：Claude proxy\n')
    res = _run("worker", workdir, src_root=sb, tag="-external-cmd", probes=())
    assert res["gate_selftest"] == {"before": [], "after": []}   # 红的是那条命令，不是闸门
    with pytest.raises(AssertionError) as e:
        _gate(res)
    msg = str(e.value)
    assert "fc-should-be-blocked --x" in msg and "没有真跑" in msg, msg
    assert "worker_app.py:" in msg and "build_app" in msg, msg       # 现场指到代码行
    # 对照：同一份 gate 拿到没变异的结果上是干净的
    _gate(dict(roles["worker"]))


def test_sandbox_an_entry_that_reaches_the_network_is_caught_by_the_gate(workdir, roles):
    """真实入口里冒出一次解析 / 连接：网络闸门拦下（没有真连）、gate 失败、报文指到
    代码行。与上一条同构——外部命令闸门有「真实调用路径上有效」的证据，网络闸门
    也必须有：它拦的是方法级入口（socket.socket.connect 等），只拿假样本自检过不算。

    主机名用保留的 .invalid 顶级域：哪个解析器都不会给出地址——闸门万一失效，
    解析失败即止，不会触达任何真实主机（连接那条同理：本机回环上没人听的端口）。
    两次各包在一个 try 里：同包一个的话，第一条被拦下的异常把第二条也带过去了，
    方法级的那个入口（socket.socket.connect_ex）就没被走到。"""
    sb = _sandbox(workdir, "mut-network")
    _mutate(sb, "src/worker_app.py",
            '    app = Flask(__name__)\n    # 二期（用户拍板「proxy 搬 worker 做掉，配置不常动」）：Claude proxy\n',
            '    app = Flask(__name__)\n'
            '    import socket as _sk\n'
            '    try:\n'
            '        _sk.getaddrinfo("fc-should-not-resolve.invalid", 80)\n'
            '    except Exception:\n'
            '        pass\n'
            '    try:\n'
            '        _sk.socket().connect_ex(("127.0.0.1", 9))\n'
            '    except Exception:\n'
            '        pass\n'
            '    # 二期（用户拍板「proxy 搬 worker 做掉，配置不常动」）：Claude proxy\n')
    res = _run("worker", workdir, src_root=sb, tag="-network", probes=())
    assert res["gate_selftest"] == {"before": [], "after": []}   # 红的是那次联网，不是闸门
    kinds = [x[0] for x in res["net_blocked"]]
    assert kinds == ["socket.getaddrinfo", "socket.connect_ex"], res["net_blocked"]
    assert res["blocked"] == [], res["blocked"]                  # 外部命令那道没被碰
    with pytest.raises(AssertionError) as e:
        _gate(res)
    msg = str(e.value)
    assert "fc-should-not-resolve.invalid" in msg and "没有真连" in msg, msg
    assert "worker_app.py:" in msg and "build_app" in msg, msg       # 现场指到代码行
    # 对照：同一份 gate 拿到没变异的结果上是干净的
    _gate(dict(roles["worker"]))


def _src(text, indent=""):
    """排版时带着缩进的源码片段：去掉排版的缩进与首尾空行，再按 indent 缩回去
    （函数体里的片段给四个空格）。"""
    lines = textwrap.dedent(text).strip("\n").split("\n")
    return "\n".join(indent + line if line else line for line in lines)


_BODY = "    "


# P1 的修法被回退成查表的样子：doc_tools 对 res_boot / skills_repo 的跨进程按需依赖
# （现为函数内直接 import + 接住 ImportError）改走能力表。
P1_REVERT = (
    (_src("""
        try:
            from src.res import res_boot
        except ImportError:
            return None
        return res_boot
    """, _BODY),
     _src("""
        from src.core import capability
        return capability.lookup("res", "res_boot")
    """, _BODY)),
    (_src("""
        try:
            from src.harness import skills_repo
        except ImportError:
            return None
        return skills_repo
    """, _BODY),
     _src("""
        from src.core import capability
        return capability.lookup("harness", "skills_repo")
    """, _BODY)),
)


def test_sandbox_reverting_the_p1_fix_to_table_lookups_lights_up_only_the_worker(workdir, roles):
    """设计稿第六节步 2 的验收：P1 的修法（res_boot / skills_repo 走直接 import）被
    回退成查能力表时，W5 必须红——而且只在 worker 里红。

    同一个副本、同一处变异，main 与 worker 各起一次：main 挂着 res 与 harness-browser，
    查得到；worker 里查不到。表本身的断言（M1~M3 / W1~W4 / W6）在两个角色里都还是
    绿的——它们对这一类问题是瞎的，这正是 W5 存在的理由。"""
    from src.doc import doc_tools as dt

    sb = _sandbox(workdir, "mut-p1-revert")
    for old, new in P1_REVERT:
        _mutate(sb, "src/doc/doc_tools.py", old, new)
    res = {role: _run(role, workdir, src_root=sb, tag="-p1-revert") for role in ("main", "worker")}
    for role in ("main", "worker"):
        _gate(res[role])
        assert os.path.normcase(res[role]["root"]) == os.path.normcase(os.path.realpath(str(sb)))
        bad = check(res[role], expected(role), role)
        assert bad == [], _fmt(bad)                      # 表还是声明的那张
    assert check_no_main_side_caps(res["worker"], main_side_caps()) == []
    assert check_w5(res["main"]["w5"]) == [], _fmt(check_w5(res["main"]["w5"]))   # 对照：main 里照常成功
    # worker：内置技能一个都不落位、环境注入失败（用户机器上实锤的两条症状）；
    # 令牌不查表，照常拿到
    bad = check_w5(res["worker"]["w5"])
    assert _kinds(bad) == {"sync", "build-env"}, _fmt(bad)
    sync = res["worker"]["w5"]["sync"]
    assert set(sync["errors"]) == set(dt.BUILTIN_SKILLS), sync["errors"]
    assert "res_boot" in res["worker"]["w5"]["build_env_crashed"], res["worker"]["w5"]
