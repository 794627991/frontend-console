# -*- coding: utf-8 -*-
"""角色化测试第 3 层：行为链——能力表里查得到的东西调得动吗；跨进程的按需依赖在它
真实的进程里走得通吗。

设计：docs/设计_角色化测试_2026-12-04.md 第三节。第 1 层证明了「表是对的」；2026-12-03
审计 P1 的教训是表对了行为也会错：doc_tools 对 res_boot / skills_repo 的依赖改成查表
之后，真实 worker 里永远落空（文档环境注入失败、内置技能不落位），而全量测试全绿。
静态守卫只验得了「查表点在它可能执行的进程里有提供者」「直接 import 包在 try 里」；
这一层在真实进程里真去查、真去调。

三条不变式（编号与设计稿一致）：

- B1 每个查表点在它可能执行的每个进程里查到的模块非 None，且具备该消费点实际调用的
  属性。清单从源码扫出（role_behavior.b1_plan），新增一个查表点自动进入验证范围。
- B2 每个跨进程直接依赖点都有一条例外登记的行为用例，在真实进程里触发它所在的函数。
  证据两层：哨兵命中（目标模块上被调用的名字换成记录器——证明这个点连上了）与行为
  判别（令牌注销了没、上传成没成功、返回的目录在不在沙箱内）。
- B3 登记表与扫描结果双向对上：多出一个依赖点没登记必红；登记了一个已不存在的点必红。
  登记表是本层唯一的手写内容。

另有一条把静态口径钉在事实上：依赖点的「缺哪个进程」是按文件归属算的
（role_behavior.home_processes），子进程自报的已加载模块是实测——两者对不上必红。

反向自检（用户令：不管方案如何，测试一定要能够提前发现问题——每一条以「没问题」为
通过的检查，都要拿已知该报的坏样本证明它会报）：

- 四个比对函数各有一条用例，把手写/改坏的报告喂进去，逐种坏法点名；
- 内存注入（零副本）：新增一处跨进程 import → B3 红；doc_tools 改回查表 → B1 的期望
  清单里 worker 多出两个键；
- 沙箱副本：每个依赖点逐个做「P1 式回退」（直接 import 改回查表），B1 与 B2 都必须
  红、且红的只有这一个点。
"""
import ast
import collections
import contextlib
import copy
import os
import re
import shutil

# AGENTS.md：起子进程的测试文件要在顶部显式设血缘标记
os.environ.setdefault("FC_TEST_CHILD", "1")

import pytest  # noqa: E402


def _runner():
    """按路径加载共用的启动器（不依赖 pytest 的 import 模式；conftest.py 的夹具
    role_results 用的也是它——行为清单走的是同一个函数，测试比对的就是下发的）。"""
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("_role_runner_for_behavior",
                                                  os.path.join(here, "helpers", "role_runner.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


RUN = _runner()
ROOT, TEMP_ROOT, ROLES = RUN.ROOT, RUN.TEMP_ROOT, RUN.ROLES
OFFLOAD = ("main", "worker")
BH = RUN.behavior()            # 清单与登记表：tests/helpers/role_behavior.py
tc = BH.tc                     # 复用的扫描器：tests/test_capability.py
TRIG = RUN.load(os.path.join(ROOT, "tests", "helpers", "role_triggers.py"), "_role_triggers_for_behavior")
_inside = RUN._inside
_run, _gate = RUN.run, RUN.gate

# 收集期算一次（调用图建一次约 2 秒）：源码在测试进程里不会变，变异一律在内存注入或
# 沙箱副本上做
SITES, PROCS, CONSUMERS = BH.scan_all()                   # 全部函数内域间 import / 进程集合 / 查表点
DEPS = BH.cross_process_deps(sites=SITES, procs=PROCS)     # {(文件, 函数, 目标): (Site, 缺的进程)}
P1_SITES = (("doc/doc_tools.py", "_res_boot", "src.res.res_boot"),
            ("doc/doc_tools.py", "_skills_repo", "src.harness.skills_repo"))


# ---------------------------------------------------------------------
# 判别：登记表里的 judge 名 → 看观察值的哪一项。返回问题列表（空 = 对）
# ---------------------------------------------------------------------

def _all(d, **want):
    d = d or {}
    return ["%s=%r（应为 %r）" % (k, d.get(k), v) for k, v in want.items() if d.get(k) != v]


def _j_runtime_dir(obs, ctx):
    d = obs.get("runtime_dir")
    if not d:
        return ["返回了空串——那是 res 域不在时的降级值，可 res 域在"]
    bad = []
    if not d.replace("/", "\\").endswith("offline_runtime\\bili"):
        bad.append("结尾不是 offline_runtime\\bili：%r" % d)
    if not _inside(ctx["root"], d):
        bad.append("不在本进程的工程根 %s 内：%r" % (ctx["root"], d))
    return bad


def _j_detect(obs, ctx):
    d = obs.get("detect") or {}
    if d.get("ok"):
        return [] if not d.get("err") else ["可用却带着不可用的原因文案：%r" % d["err"]]
    if (d.get("err") or "").startswith("billion-context 不可用"):
        return []
    return ["不可用却没有原因文案：%r" % d]


def _j_roots(obs, ctx):
    return [] if obs.get("probe") in (obs.get("roots") or []) else [
        "预置的工程目录不在结果里：%r" % (obs.get("roots"),)]


def _j_sentinel_dir(obs, ctx):
    want = TRIG.sentinel_value("src.harness.consts", "_UPLOAD_DIR")
    return [] if obs.get("dir") == want else [
        "没有把 consts._UPLOAD_DIR 的哨兵串原样带回（拿到 %r）——走的是降级分支，拼出的路径"
        "只是碰巧同值" % (obs.get("dir"),)]


def _j_migrate_rebind(obs, ctx):
    """迁移补绑（域都在的进程里）：迁移照常成功，且五个 worker 侧模块的补绑全部发生
    ——哨兵串被迁移的赋值覆盖成新目录下的对应文件名，读回即证据。

    可裁剪域（lanzi）的补绑走 app_state 的登记，不在这里直接 import：模块**已加载**
    （触发器报 optional_loaded）时它的补绑必须发生；没加载时不得凭空出现。两头都查——
    只查一头的话，「永远报未加载」就能恒绿。"""
    if obs.get("code") != 200 or obs.get("ok") is not True:
        bad = ["迁移应当照常成功，实际 code=%r ok=%r err=%r"
               % (obs.get("code"), obs.get("ok"), obs.get("err", "<没报>"))]
    else:
        bad = []
    want = {"src.harness.meta._META_FILE", "src.harness.consts._UPLOAD_DIR",
            "src.harness.routes._UPLOAD_DIR", "src.net.proxy.DATA_DIR",
            "src.net.proxy_usage.DATA_DIR"}
    got = set(obs.get("rebind") or [])
    miss = sorted(want - got)
    if miss:
        bad.append("补绑没生效：%s（obs=%r）" % (miss, obs.get("rebind", "<没报>")))
    if "optional_loaded" not in obs:
        bad.append("触发器没有报 optional_loaded（可裁剪域的模块在不在）——这一项没被检查")
        return bad
    loaded, got_opt = set(obs.get("optional_loaded") or []), set(obs.get("optional_rebind") or [])
    for mod, attr, _fname in TRIG._MIGRATE_REBIND_OPTIONAL:
        name = "%s.%s" % (mod, attr)
        if mod in loaded and name not in got_opt:
            bad.append("可裁剪域的模块 %s 已加载，迁移后它的补绑没发生：%s（obs=%r）"
                       % (mod, name, obs.get("optional_rebind", "<没报>")))
        if mod not in loaded and name in got_opt:
            bad.append("模块 %s 没加载却报了它的补绑 %s——读回与自报对不上" % (mod, name))
    return bad


def test_migrate_rebind_judge_checks_the_optional_domain_both_ways():
    """判定函数自检（空结果必须证明会报）：可裁剪域「已加载却没补绑」与「没加载却报了
    补绑」都要红；对得上才绿；触发器漏报 optional_loaded 也要红。"""
    good = {"code": 200, "ok": True, "rebind": [
        "src.harness.meta._META_FILE", "src.harness.consts._UPLOAD_DIR",
        "src.harness.routes._UPLOAD_DIR", "src.net.proxy.DATA_DIR", "src.net.proxy_usage.DATA_DIR"],
        "optional_loaded": [], "optional_rebind": []}
    assert _j_migrate_rebind(good, None) == []
    names = ["%s.%s" % (m, a) for m, a, _f in TRIG._MIGRATE_REBIND_OPTIONAL]
    loaded = dict(good, optional_loaded=[m for m, _a, _f in TRIG._MIGRATE_REBIND_OPTIONAL],
                  optional_rebind=names)
    assert _j_migrate_rebind(loaded, None) == []                     # 已加载且补绑发生：绿
    for bad_obs, word in ((dict(loaded, optional_rebind=[]), "已加载"),
                          (dict(good, optional_rebind=names), "没加载却报了"),
                          ({k: v for k, v in good.items() if k != "optional_loaded"}, "optional_loaded")):
        got = _j_migrate_rebind(bad_obs, None)
        assert got and word in got[-1], (bad_obs, got)


def _j_reprobe(obs, ctx):
    msgs = obs.get("msgs") or []
    if any("已刷新" in m for m in msgs) and not any("失败" in m for m in msgs):
        return []
    return ["say 收到的是 %r" % msgs]


def _j_panel_hook(obs, ctx):
    """文档监视的钩子：自动打开认的类型与真源一致（doc_tools.AUTO_OPEN_EXTS——底表
    doc_anchor.EXT_KIND 减去面板渲染不了的 doc / xls / csv / ppt，再减去纯文本类
    txt / json）与其中图片的那部分；打开入口可调用，且真的连到了 open_in_panel——
    不存在的路径被它的路径校验拒掉，说明调用走到了 doc 域的代码里。"""
    from src.doc import doc_tools as dt
    from src.doc.doc_anchor import EXT_KIND, KIND_IMAGE, KIND_TEXT
    d = obs.get("panel_hook") or {}
    bad = []
    if d.get("exts") != sorted(dt.AUTO_OPEN_EXTS):
        bad.append("类型集合不是 doc_tools.AUTO_OPEN_EXTS：%r" % (d.get("exts"),))
    if sorted(d.get("exts") or ()) != sorted(e for e, k in EXT_KIND.items()
                                             if e not in dt.PANEL_UNRENDERED and k != KIND_TEXT):
        bad.append("类型集合与底表对不上（EXT_KIND 减去面板渲染不了的、再减去纯文本类）：%r"
                   % (d.get("exts"),))
    if set(d.get("exts") or ()) & {e for e, k in EXT_KIND.items() if k == KIND_TEXT}:
        bad.append("自动打开认了 txt / json（用户令 2026-12-06：一律不自动打开）：%r" % (d.get("exts"),))
    if "md" not in (d.get("exts") or ()):
        bad.append("自动打开不认 md（它是交付物本身）：%r" % (d.get("exts"),))
    if d.get("images") != sorted(e for e, k in EXT_KIND.items() if k == KIND_IMAGE):
        bad.append("图片类型集合不对：%r" % (d.get("images"),))
    if d.get("opener") is not True:
        bad.append("打开入口不可调用：%r" % (d.get("opener"),))
    if d.get("rejected") is not True:
        bad.append("打开入口没有连到 open_in_panel（不存在的路径应被路径校验拒掉）：%r"
                   % (d.get("rejected"),))
    return bad


def test_panel_hook_judge_goes_red():
    """判定会报：真实的类型集合过；多认 txt、少认 md、图片缺了、入口不可调、没连到
    open_in_panel，各报一条。没有观察值时也要报——空结果不能读成「都对」。"""
    from src.doc import doc_tools as dt
    real = {"exts": sorted(dt.AUTO_OPEN_EXTS), "images": sorted(dt.AUTO_OPEN_IMAGE_EXTS),
            "opener": True, "rejected": True}
    assert _j_panel_hook({"panel_hook": real}, None) == []                       # 对照
    for patch, word in (({"exts": sorted(dt.AUTO_OPEN_EXTS) + ["txt"]}, "txt / json"),
                        ({"exts": [e for e in sorted(dt.AUTO_OPEN_EXTS) if e != "md"]}, "md"),
                        ({"images": []}, "图片类型集合"),
                        ({"opener": False}, "打开入口不可调用"),
                        ({"rejected": False}, "没有连到 open_in_panel")):
        bad = _j_panel_hook({"panel_hook": dict(real, **patch)}, None)
        assert bad and any(word in b for b in bad), (patch, bad)
    assert _j_panel_hook({}, None) and _j_panel_hook({"panel_hook": None}, None)


JUDGES = collections.OrderedDict((
    ("none", lambda obs, ctx: []),                 # 只看哨兵命中
    ("module_returned", lambda obs, ctx: _all(obs.get(ctx["item"]), is_module=True)),
    ("doc_env_token", lambda obs, ctx: _all(obs.get("doc_env"), token=True, env_token=True, valid=True)),
    ("token_revoked", lambda obs, ctx: _all(obs.get(ctx["item"]), had_token=True, cleared=True, revoked=True)),
    ("panel_hook", _j_panel_hook),
    ("runtime_dir_inside", _j_runtime_dir),
    ("detect_consistent", _j_detect),
    ("upload_ok", lambda obs, ctx: _all(obs, status=200, ok=True, inside=True)),
    ("roots_have_probe", _j_roots),
    ("sentinel_dir", _j_sentinel_dir),
    ("reprobe_refreshed", _j_reprobe),
    ("migrate_rebind", _j_migrate_rebind),
))


# ---------------------------------------------------------------------
# 比对：纯函数，输入是子进程报上来的事实
# ---------------------------------------------------------------------

def check_b1(report, plan):
    """report: {进程: 子进程报回的 behavior["b1"]}；plan: {进程: 查表清单}。"""
    bad = []
    for role in sorted(plan):
        got = report.get(role) or {}
        for it in plan[role]:
            key = "%s/%s" % (it["dom"], it["mod"])
            r = got.get(key)
            if r is None:
                bad.append(("B1", "%s 进程没有查 %s" % (role, key)))
            elif r.get("error"):
                bad.append(("B1", "%s 进程查 %s 抛了：%s" % (role, key, r["error"])))
            elif not r.get("found"):
                bad.append(("B1", "%s 进程查不到 %s——查表点在这个进程里落空（审计 P1 的形态）" % (role, key)))
            elif r.get("missing"):
                bad.append(("B1", "%s 进程的 %s 缺属性 %s" % (role, key, r["missing"])))
    return bad


TAG = "src/%s 的 %s() → %s"          # 问题文本里点名依赖点的固定写法（_named_points 认它）


def check_b2(report, plan, reg=None, root_of=None):
    """report: {进程: 子进程报回的 behavior["b2"]}；plan: {进程: 触发清单}。
    ``reg`` 缺省是真实登记表——比对时拿它解释清单里每个点「该看哪一项、怎么判」。

    证据精确到「所在函数**亲自**调到了目标模块上的那个名字」（子进程报的 callers）：
    只看「命中过」不够——session.close() 与 kill_proc() 都调 doc_tools.revoke_token 撤
    同一个令牌，close() 里那条依赖坏了，kill_proc() 紧接着会把令牌撤掉，命中照旧、
    行为也完全等价。"""
    reg = BH.REG if reg is None else reg
    bad = []
    for role in sorted(plan):
        got = report.get(role) or {}
        for t in plan[role]:
            where = "%s 进程的 %s" % (role, t["trigger"])
            r = got.get(t["trigger"])
            if r is None:
                bad.append(("B2", "%s 没有结果（子进程没有执行这个触发器）" % where))
                continue
            for k in r.get("skipped") or []:
                bad.append(("B2", "%s：目标模块上没有 %s（清单与源码对不上）" % (where, k)))
            if r.get("crashed"):
                bad.append(("B2", "%s 崩了：%s" % (where, r["crashed"])))
            callers, noncallable = r.get("callers") or {}, r.get("noncallable") or []
            obs = r.get("obs") or {}
            for pt in t["points"]:
                rel, func, target = pt["file"], pt["func"], pt["target"]
                tag = TAG % (rel, func, target)
                entry = reg[(rel, func, target)]
                # 闭包形态（依赖点返回一个函数、真正的调用在它里面）：登记的是闭包名
                who = entry.get("caller", func)
                for full in pt["names"]:
                    if full in noncallable:
                        continue          # 常量：哨兵串由判别函数在观察值里认
                    if who not in callers.get(full, ()):
                        bad.append(("B2", "%s：%s 没有亲自走到 %s——依赖点没连上"
                                     % (where, tag, full)))
                entry = reg[(rel, func, target)]
                ctx = dict(item=entry["item"], key=(rel, func, target), root=(root_of or {}).get(role))
                for b in JUDGES[entry["judge"]](obs, ctx):
                    bad.append(("B2", "%s：%s 行为不对（%s）：%s" % (where, tag, entry["why"], b)))
    return bad


_TAG_RE = re.compile(r"src/(\S+) 的 (\S+)\(\) → (\S+)")


def named_points(bad, entries=None):
    """问题列表里被点名的依赖点 {(文件, 函数, 目标)}。触发器级的问题（没结果 / 崩了 /
    目标上没这个名字）指不到具体是哪个点——``entries`` 给了就把该触发器名下的点全算上。"""
    pts = {(m.group(1), m.group(2), m.group(3)) for _k, t in bad for m in [_TAG_RE.search(t)] if m}
    for _k, t in bad:
        m = re.search(r"进程的 (\w+)", t)
        if entries is not None and m and not _TAG_RE.search(t):
            pts |= {(p["file"], p["func"], p["target"])
                    for e in entries if e["trigger"] == m.group(1) for p in e["points"]}
    return pts


def check_b3(deps, reg=None):
    """登记表 ↔ 扫描结果，双向。"""
    reg = BH.REG if reg is None else reg
    bad = []
    for rel, func, target in sorted(set(deps) - set(reg)):
        bad.append(("B3", "src/%s 的 %s() 依赖 %s（在 %s 进程里默认不加载），登记表里没有它"
                          "——补一条触发方式（tests/helpers/role_behavior.py 的 REG）"
                          % (rel, func, target, "/".join(sorted(deps[(rel, func, target)][1])))))
    for rel, func, target in sorted(set(reg) - set(deps)):
        bad.append(("B3", "登记表里的 src/%s %s() → %s 已经不是跨进程依赖点——登记过期，删掉"
                          % (rel, func, target)))
    return bad


DECLARED_CAPS, _decl_problems = tc.declared_capabilities()     # {(域, 子模块)}：各域 plugin.py 的 provides
# 解析声明时出的毛病（provides 不是字面量、EXPORTS 里缺项……）不许咽下去：咽了，
# check_lack_side 的「缺的进程里不该有它」就按一份缩小的清单去比，漏报无声
assert not _decl_problems, "各域 plugin.py 的 provides 解析有问题，能力口径不可信：%r" % (_decl_problems,)


def check_lack_side(deps, caps_by_role, declared=DECLARED_CAPS):
    """拿实测钉住 B2 的前提：跨进程直接依赖点的目标若是它所在域对外提供的能力，那么在
    「缺」的进程里，能力表必须没有它——查表一定落空，所以这一处非直接 import 不可。
    能力表用子进程自报的 caps（第 1 层），不靠文件归属规则推定。

    为什么不用「子进程已加载了哪些模块」来对口径：那个事实分不清两类噪声——worker 的
    sys.modules 里有 src.res.res_boot，是 proxy 模块顶层调用 _bili_runtime_dir() 时靠那条
    直接 import 连带拉进来的，不是挂载带来的；res.fcpk 在 main 里默认没加载，只是延迟
    加载，同域同进程。能力那一侧没有这种歧义。"""
    bad = []
    if not declared:
        bad.append(("能力", "没有登记任何能力（declared_capabilities 为空）——这条检查出不了结论"))
    for role in OFFLOAD:
        if not caps_by_role.get(role):
            bad.append(("能力", "没有 %s 进程的能力表（子进程没自报 caps？）——这条检查出不了结论" % role))
    for (rel, func, target), (_site, lack) in sorted(deps.items()):
        dom, sub = target.split(".")[1:3]
        if (dom, sub) not in declared:
            continue               # 域内私有模块：本来就不是能力，只能直接 import
        for role in sorted(lack):
            if ("%s/%s" % (dom, sub)) in caps_by_role.get(role, ()):
                bad.append(("能力", "src/%s 的 %s() → %s 算作在 %s 进程里缺，可 %s 的能力表里有 "
                                    "%s/%s——那里查表就查得到。要么文件归属的口径错了，要么有插件"
                                    "改成两个进程都提供它了"
                            % (rel, func, target, role, role, dom, sub)))
    return bad


def _nested_funcs(rel, func):
    """src/<rel> 里名叫 func 的那个函数（模块级的，或某个类的方法）内部嵌套定义的函数名。
    文件读不到 / 解析不了直接抛——静默跳过等于那一项完全不设防。"""
    with open(os.path.join(ROOT, "src", *rel.split("/")), encoding="utf-8-sig") as f:
        tree = ast.parse(f.read())
    names = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == func:
            names.update(m.name for m in ast.walk(n)
                         if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m is not n)
    return names


def check_registry_is_well_formed(reg=None):
    """登记表自己要说得通：触发器名、判别名都真实存在；block 只截断该点真的会调用的名字；
    登记了 caller 的，它必须是依赖点所在函数里嵌套定义的函数（闭包形态下运行期调用帧
    是闭包的名字）——不然把触发器与 caller 一起改成随便什么名字，就能绕过这个依赖点。"""
    reg = BH.REG if reg is None else reg
    bad = []
    for (rel, func, target), entry in reg.items():
        if entry["trigger"] not in TRIG.TRIGGERS:
            bad.append(("登记", "src/%s %s() → %s：触发器 %r 不存在" % (rel, func, target, entry["trigger"])))
        if entry["judge"] not in JUDGES:
            bad.append(("登记", "src/%s %s() → %s：判别名 %r 不存在" % (rel, func, target, entry["judge"])))
        if not entry.get("why"):
            bad.append(("登记", "src/%s %s() → %s：没写「为什么是跨进程的」" % (rel, func, target)))
        caller = entry.get("caller")
        if caller is not None and caller not in _nested_funcs(rel, func):
            bad.append(("登记", "src/%s %s() → %s：caller %r 不是它里面嵌套定义的函数"
                        % (rel, func, target, caller)))
    return bad


# ---------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------

@pytest.fixture()
def roles(role_results):
    return role_results


def _b1(roles):
    return {r: (roles[r].get("behavior") or {}).get("b1") or {} for r in ROLES}


def _b2(roles):
    return {r: (roles[r].get("behavior") or {}).get("b2") or {} for r in ROLES}


def _caps(roles):
    return {r: set(roles[r]["caps"]) for r in OFFLOAD}


def _kinds(bad):
    return {k for k, _t in bad}


def _fmt(bad):
    return "\n  ".join("%s %s" % x for x in bad)


def test_children_ran_the_behavior_stage_with_the_plan_that_was_sent(roles):
    plan = RUN.behavior_plan()
    for role in ROLES:
        b = roles[role].get("behavior")
        assert isinstance(b, dict) and isinstance(b.get("b1"), dict), "子进程没有自报 behavior.b1"
        assert set(b["b1"]) == {("%s/%s" % (it["dom"], it["mod"])) for it in plan[role]["b1"]}
    for role in OFFLOAD:
        assert set(roles[role]["behavior"]["b2"]) == {t["trigger"] for t in plan[role]["b2"]}


def test_the_scan_sees_what_the_design_says():
    """空结果自检：扫描器坏了（一处都扫不到）时，后面每一条都会「没问题」。"""
    assert len(SITES) >= 14 and len(DEPS) >= 12 and len(CONSUMERS) >= 49, (len(SITES), len(DEPS), len(CONSUMERS))
    assert set(P1_SITES) <= set(DEPS), "P1 本尊的两个点没被扫成跨进程依赖点"
    assert set(DEPS) <= set(SITES)
    assert all(lack <= set(OFFLOAD) and lack for _s, lack in DEPS.values())


def test_registry_is_well_formed():
    assert check_registry_is_well_formed() == [], _fmt(check_registry_is_well_formed())


def test_registry_matches_the_scan_in_both_directions():
    assert check_b3(DEPS) == [], _fmt(check_b3(DEPS))


def test_every_lookup_is_satisfiable_where_the_consumer_runs(roles):
    """B1。"""
    plan = RUN.behavior_plan()
    assert sum(len(v["b1"]) for v in plan.values()) >= 30
    bad = check_b1(_b1(roles), {r: plan[r]["b1"] for r in ROLES})
    assert bad == [], _fmt(bad)


def _single_point_plan(key):
    role = sorted(DEPS[key][1])[0]
    return {role: BH.b2_plan({key: DEPS[key]})[role]}


@pytest.mark.parametrize("key", sorted(DEPS), ids=["%s:%s" % k[:2] for k in sorted(DEPS)])
def test_cross_process_dependency_point_is_reached_in_the_real_process(roles, key):
    """B2：一个依赖点一条用例——在「缺」的那个进程里触发它所在的函数，哨兵命中且行为判别通过。"""
    assert len(DEPS[key][1]) == 1, "一个点缺多个进程（%r）：下面的用例只验第一个" % sorted(DEPS[key][1])
    plan = _single_point_plan(key)
    bad = check_b2(_b2(roles), plan, root_of={r: roles[r]["_root"] for r in ROLES})
    assert bad == [], _fmt(bad)


def test_where_a_dependency_point_is_missing_the_capability_table_has_nothing_to_offer(roles):
    """B2 的前提拿实测钉住：缺的那个进程里，查表一定落空。"""
    caps = _caps(roles)
    assert all(caps[r] for r in OFFLOAD)
    n_caps = sum(1 for (_r, _f, target), (_s, _lack) in DEPS.items()
                 if tuple(target.split(".")[1:3]) in DECLARED_CAPS)
    assert n_caps >= 8, "依赖点里只有 %d 个的目标是能力——这条检查在空转" % n_caps
    assert check_lack_side(DEPS, caps) == [], _fmt(check_lack_side(DEPS, caps))


# ---- 反向自检：比对函数逐种坏法必报 -------------------------------------

def test_b1_check_goes_red(roles):
    plan = {r: RUN.behavior_plan()[r]["b1"] for r in ROLES}
    good = _b1(roles)
    assert check_b1(good, plan) == []                           # 对照
    key = sorted(good["worker"])[0]

    def red(mutate, role="worker"):
        r = copy.deepcopy(good)
        mutate(r[role])
        return check_b1(r, plan)

    assert _kinds(red(lambda d: d.pop(key))) == {"B1"}                     # 没查
    assert _kinds(red(lambda d: d[key].update(found=False))) == {"B1"}     # 查不到（P1 的形态）
    assert _kinds(red(lambda d: d[key].update(missing=["__fc_no_such_attr__"]))) == {"B1"}   # 缺属性
    assert _kinds(red(lambda d: d[key].update(error="RuntimeError: boom"))) == {"B1"}        # 查表抛了
    assert _kinds(red(lambda d: d.clear())) == {"B1"}                      # 整份没有
    # 对照：坏在别的进程，只报那个进程——每个进程的结论互不顶替
    mkey = sorted(good["main"])[0]
    bad = red(lambda d: d[mkey].update(found=False), role="main")
    assert bad and all(t.startswith("main 进程") for _k, t in bad), _fmt(bad)
    # 没有 inline 的查表结果也算问题：那个形态下全部插件同进程，查不到就是挂载出了事
    assert _kinds(red(lambda d: d.clear(), role="inline")) == {"B1"}


def test_b2_check_goes_red(roles):
    key = ("harness/session.py", "close", "src.doc.doc_tools")       # 有哨兵证据、观察项全是布尔
    assert key in DEPS
    plan = _single_point_plan(key)
    role = sorted(DEPS[key][1])[0]
    trig = plan[role][0]["trigger"]
    entries = plan[role]
    root_of = {r: roles[r]["_root"] for r in ROLES}
    good = _b2(roles)
    assert check_b2(good, plan, root_of=root_of) == []               # 对照
    one = entries[0]["points"][0]["names"][0]                        # src.doc.doc_tools.revoke_token
    r0 = good[role][trig]
    assert one not in r0["noncallable"] and key[1] in r0["callers"][one], (
        "这条用例的前提：%s 亲自调到了 %s" % (key[1], one))

    def red(mutate):
        r = copy.deepcopy(good)
        mutate(r[role][trig])
        return check_b2(r, plan, root_of=root_of)

    # 哨兵证据：别的函数调了不算数——close() 与 kill_proc() 调的是同一个 revoke_token
    assert named_points(red(lambda x: x["callers"][one].remove(key[1])), entries) == {key}
    assert named_points(red(lambda x: x.update(callers={})), entries) == {key}
    assert named_points(red(lambda x: x.pop("callers")), entries) == {key}     # 没自报调用者 = 没走到
    boom = "AttributeError: 'NoneType' object has no attribute '_cg_argv'"
    assert _kinds(red(lambda x: x.update(crashed=boom))) == {"B2"}
    assert named_points(red(lambda x: x.update(obs=None)), entries) == {key}  # 没有观察值
    # 假名字不带 src. 前缀：test_import_targets_exist 会把 src.x.y 形状的字符串当成真实引用去核
    assert _kinds(red(lambda x: x["skipped"].append("nowhere.x.y.z"))) == {"B2"}   # 目标上没这个名字
    assert named_points(red(lambda x: x.clear()), entries) == {key}           # 子进程什么都没报

    def break_obs(x):                   # 让行为判别失败：把判别函数实际看的那个观察项翻一个布尔
        item = x["obs"][BH.REG[key]["item"]]
        k0 = next(iter(item))
        item[k0] = not item[k0]
    assert named_points(red(break_obs), entries) == {key}

    r = copy.deepcopy(good)
    r[role].pop(trig)
    assert named_points(check_b2(r, plan, root_of=root_of), entries) == {key}   # 没有这个触发器的结果
    # 每个登记点、它的每一个被调用名字：把「所在函数」从调用者里单独抹掉都必须红——
    # 没有一个点是靠别的函数调的、或别的证据蒙混过去的
    for k2 in sorted(DEPS):
        p2 = _single_point_plan(k2)
        role2 = sorted(DEPS[k2][1])[0]
        trig2 = p2[role2][0]["trigger"]
        who = BH.REG[k2].get("caller", k2[1])        # 亲自调用的是谁（闭包形态登记的是闭包名）
        for full in p2[role2][0]["points"][0]["names"]:
            rr = copy.deepcopy(good)
            if full in rr[role2][trig2]["noncallable"]:
                continue
            assert who in rr[role2][trig2]["callers"].get(full, ()), (k2, full)   # 前提：真实报告里有它
            rr[role2][trig2]["callers"][full] = [c for c in rr[role2][trig2]["callers"][full] if c != who]
            bad = check_b2(rr, p2, root_of=root_of)
            assert _kinds(bad) == {"B2"} and named_points(bad, p2[role2]) == {k2}, (k2, full, _fmt(bad))


def test_b2_caller_field_is_not_a_free_pass(roles):
    """闭包形态的依赖点（登记了 caller = 闭包名）：证据仍然必须是「那个闭包亲自调到了」。
    把闭包名从调用者里抹掉 → 红；把登记里的 caller 去掉（按缺省认依赖点自己）→ 也红，
    因为运行期真正调用的是闭包、不是外层函数。caller 只是把「谁调的」写对，不是放水。"""
    key = ("harness/session.py", "_doc_panel_hook", "src.doc.doc_tools")
    assert BH.REG[key].get("caller") == "panel_opener"
    plan = _single_point_plan(key)
    role = sorted(DEPS[key][1])[0]
    trig = plan[role][0]["trigger"]
    entries = plan[role]
    root_of = {r: roles[r]["_root"] for r in ROLES}
    good = _b2(roles)
    assert check_b2(good, plan, root_of=root_of) == []                       # 对照
    one = next(n for n in entries[0]["points"][0]["names"] if n.endswith(".open_in_panel"))
    callers = good[role][trig]["callers"][one]
    assert "panel_opener" in callers and key[1] not in callers, callers     # 前提：调用的是闭包
    r = copy.deepcopy(good)
    r[role][trig]["callers"][one] = [c for c in callers if c != "panel_opener"]
    bad = check_b2(r, plan, root_of=root_of)
    assert _kinds(bad) == {"B2"} and named_points(bad, entries) == {key}, _fmt(bad)
    strict = copy.deepcopy(BH.REG)
    strict[key] = dict(strict[key])
    strict[key].pop("caller")
    bad = check_b2(good, plan, reg=strict, root_of=root_of)
    assert _kinds(bad) == {"B2"} and named_points(bad, entries) == {key}, _fmt(bad)


def test_b3_check_goes_red():
    assert check_b3(DEPS) == []                                       # 对照
    key = sorted(DEPS)[0]
    less = collections.OrderedDict((k, v) for k, v in BH.REG.items() if k != key)
    bad = check_b3(DEPS, reg=less)
    assert _kinds(bad) == {"B3"} and key[1] in bad[0][1], _fmt(bad)    # 少登记一条
    more = collections.OrderedDict(BH.REG)
    more[("res/data_hygiene.py", "uploads_dir", "src.harness.meta")] = dict(next(iter(more.values())))
    bad = check_b3(DEPS, reg=more)
    assert _kinds(bad) == {"B3"} and "登记过期" in bad[0][1], _fmt(bad)   # 多登记一条
    assert len(check_b3({}, reg=BH.REG)) == len(BH.REG) == len(check_b3(DEPS, reg={}))   # 整份对不上


def test_lack_side_check_goes_red(roles):
    caps = _caps(roles)
    assert check_lack_side(DEPS, caps) == []                          # 对照
    key = next(k for k in sorted(DEPS) if tuple(k[2].split(".")[1:3]) in DECLARED_CAPS)
    cap = "/".join(key[2].split(".")[1:3])
    sharing = sum(1 for k in DEPS if "/".join(k[2].split(".")[1:3]) == cap)   # 一个能力可被几个点共享
    r = {k: set(v) for k, v in caps.items()}
    r[sorted(DEPS[key][1])[0]].add(cap)                                 # 缺的进程里竟然查得到
    bad = check_lack_side(DEPS, r)
    assert _kinds(bad) == {"能力"} and len(bad) == sharing, _fmt(bad)
    assert all(cap in t for _k, t in bad), _fmt(bad)
    # 空结果不能读成「都查不到」：没有能力表、没有能力登记，都是出不了结论
    assert _kinds(check_lack_side(DEPS, {})) == {"能力"}
    assert _kinds(check_lack_side(DEPS, {"main": set(), "worker": set()})) == {"能力"}
    assert _kinds(check_lack_side(DEPS, caps, declared=set())) == {"能力"}


def test_well_formed_check_goes_red():
    assert check_registry_is_well_formed() == []
    bad = check_registry_is_well_formed({("a/b.py", "f", "nowhere.c.d"): dict(
        trigger="t_nope", judge="nope", item=None, why="")})
    assert len(bad) == 3 and _kinds(bad) == {"登记"}, bad
    # caller：写成依赖点自己的名字、或随便一个名字，都不是「那个函数里嵌套定义的函数」。
    # 触发器与 caller 一起改就能绕过依赖点的那个洞，堵在这里
    key = ("harness/session.py", "_doc_panel_hook", "src.doc.doc_tools")
    assert key in BH.REG and BH.REG[key].get("caller")     # 前提：确有一处登记了 caller
    for fake in ("_doc_panel_hook", "doc_tools", "open_in_panel"):
        reg = dict(BH.REG)
        reg[key] = dict(BH.REG[key], caller=fake)
        bad = check_registry_is_well_formed(reg)
        assert len(bad) == 1 and "caller %r" % fake in bad[0][1], bad
    good = dict(BH.REG)
    good[key] = dict(BH.REG[key], caller="panel_opener")
    assert check_registry_is_well_formed(good) == []       # 对照：真是嵌套函数的名字就过
    assert "panel_opener" in _nested_funcs("harness/session.py", "_doc_panel_hook")


# ---- 反向自检：内存注入（零副本）----------------------------------------

def _inject(rel, old, new):
    """内存注入：只改一个文件的一段文本，不落盘（test_capability 的 read_fn 约定：
    _fc_changed / _fc_scans / _fc_parts）。锚点必须恰好出现一次。"""
    full = os.path.normcase(os.path.join(tc.SRC, *rel.split("/")))
    raw = tc._read(full)
    nl = "\r\n" if "\r\n" in raw else "\n"
    old, new = old.replace("\n", nl), new.replace("\n", nl)

    def rf(path):
        s = tc._read(path)
        if os.path.normcase(path) == full:
            assert s.count(old) == 1, "注入锚点在 src/%s 里出现 %d 次（应恰好 1 次）" % (rel, s.count(old))
            s = s.replace(old, new, 1)
        return s
    rf._fc_changed, rf._fc_scans, rf._fc_parts = {full}, {}, {}
    return rf


def test_in_memory_a_new_cross_process_import_is_unregistered():
    """res 的函数里多出一条对 harness.meta 的直接 import：扫描多一个依赖点，B3 报未登记。"""
    rf = _inject("res/data_hygiene.py",
                 "    try:\n        from src.harness.consts import _UPLOAD_DIR\n",
                 "    try:\n        from src.harness.consts import _UPLOAD_DIR\n"
                 "        from src.harness import meta as _role_mx\n")
    got = BH.cross_process_deps(read_fn=rf)
    new = ("res/data_hygiene.py", "uploads_dir", "src.harness.meta")
    assert new in got and got[new][1] == {"main"}, "注入没有产生预期的跨进程依赖点"
    bad = check_b3(got)
    assert _kinds(bad) == {"B3"} and len(bad) == 1 and "src.harness.meta" in bad[0][1], _fmt(bad)
    assert set(got) - set(DEPS) == {new} and set(DEPS) <= set(got)   # 注入只多了这一个点


def test_in_memory_reverting_doc_tools_to_table_lookups_puts_both_keys_in_the_worker_plan():
    """P1 式回退（doc_tools 改回查表）在静态侧的表现：worker 的查表期望里多出改掉的那个键。"""
    def keys_of(items):
        return {("%s/%s" % (it["dom"], it["mod"])) for it in items}

    plan = BH.b1_plan(sites=CONSUMERS, procs=PROCS)
    assert not ({"res/res_boot", "harness/skills_repo"} & keys_of(plan["worker"])), (
        "worker 自己不提供 res_boot / skills_repo，不该有查这两个键的消费点")
    rf = _inject("doc/doc_tools.py",
                 "    try:\n        from src.res import res_boot\n    except ImportError:\n"
                 "        return None\n    return res_boot\n",
                 "    from src.core import capability as _cap\n"
                 "    return _cap.lookup('res', 'res_boot')\n")
    mut = BH.b1_plan(read_fn=rf)
    # doc_tools 在 main 与 worker 两个进程里都会被执行：改回查表后，两边的期望里都多出这个键
    assert keys_of(mut["worker"]) == keys_of(plan["worker"]) | {"res/res_boot"}, (
        "改回查表之后，worker 的期望里应该出现 res/res_boot（worker 里没有提供者）")
    assert keys_of(mut["main"]) == keys_of(plan["main"]) | {"res/res_boot"}
    assert "harness/skills_repo" not in keys_of(mut["worker"])        # 第二个点没动，不该出现


# ---- 反向自检：沙箱副本里逐点做「P1 式回退」------------------------------

def _sandbox(workdir, name):
    """把 src/ 与 skills/ 拷进沙箱（与 test_role_smoke._sandbox 同款；skills 是 W5 的同步要读的）。"""
    dst = workdir / name
    for d in ("src", "skills"):
        shutil.copytree(os.path.join(ROOT, d), str(dst / d),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyd", "*.c", "_fcpk_key.py"))
    assert _inside(TEMP_ROOT, str(dst)), dst
    return dst


@pytest.fixture(scope="module")
def sandbox(role_workdir):
    """每个变异用例共用一份副本：每个用例改一处、用完原样写回。"""
    return _sandbox(role_workdir, "mut-behavior")


def _called_at_top_level(tree, func):
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for n in ast.walk(stmt):
            if isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute)) and (
                    n.func.id if isinstance(n.func, ast.Name) else n.func.attr) == func:
                return True
    return False


def _p1_regression(src, site):
    """把一个依赖点的直接 import 改回查表，返回变异后的全文（换行与 BOM 原样保留）。
    与 P1 的原貌一致：函数体其余不动，拿到 None 之后各走各的降级——静默，不崩。"""
    bom = src.startswith("\ufeff")
    body = src[1:] if bom else src
    nl = "\r\n" if "\r\n" in body else "\n"
    tree = ast.parse(body)
    lines = body.split(nl)
    dom, sub = site.target.split(".")[1:3]
    # 两种 import 形态都认：保留的直接导入既有 `from X import Y`，也有迁移重绑的
    # `import src.harness.meta as _hm`（ast.Import）——只筛 ImportFrom 会让后者
    # 「对不上」（批 3 下沉 data_routes 时实锤）
    stmts = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
             and any(n.lineno == s.lineno and n.end_lineno == s.end_lineno for s in site.stmts)]
    assert len(stmts) == len(site.stmts), "沙箱副本里的 import 语句与真实源码对不上（%s）" % (site.key,)
    guard = _called_at_top_level(tree, site.func)
    for n in sorted(stmts, key=lambda n: -n.lineno):
        ind = " " * n.col_offset
        repl = [ind + "from src.core.capability import lookup as _fc_lookup    # 变异：P1 式回退"]
        first = None
        for bind, mod, attr in tc._import_edges(n, site.rel):
            if mod != site.target:
                continue
            first = first or bind
            if attr is None:
                repl.append(ind + "%s = _fc_lookup(%r, %r)" % (bind, dom, sub))
            else:
                repl.append(ind + "%s = getattr(_fc_lookup(%r, %r), %r, None)" % (bind, dom, sub, attr))
        if guard:
            # 函数在模块顶层就被调用（proxy._bili_runtime_dir）：不兜这一下，None 上调属性
            # 会让 worker 整个起不来——那是「崩」，不是要验的「静默坏」。抛 ImportError
            # 正好走函数自己原有的「目标域不在」分支
            repl.append(ind + "if %s is None:\n" % first + ind + "    raise ImportError(%r)" % site.target)
        lines[n.lineno - 1:n.end_lineno] = repl
    return ("\ufeff" if bom else "") + nl.join(lines)


@contextlib.contextmanager
def _patched(sb, rel, text):
    p = sb / "src" / rel
    raw = p.read_bytes()
    # 带上界重试（刚拷进沙箱的文件可能正被安全软件扫描）。真写不进去时：文件没变就只让
    # 本用例失败，变了才记进 POISONED、这份共享副本之后的子进程调用一律先被拦下。
    # 副本是共享的：用完（断言失败也要）原样写回
    RUN.write_back(p, text.encode("utf-8"), original=raw)
    try:
        yield
    finally:
        RUN.write_back(p, raw)


def _upstream_of(rel, func):
    """沿调用链能走到 (rel, func) 的函数集合（含自身）——变异它会波及谁。边复用
    tc._file_part（与进程传播同一张调用图）。"""
    callers = collections.defaultdict(set)
    for full in tc._py_files():
        r = os.path.relpath(full, tc.SRC).replace(os.sep, "/")
        _funcs, edges, _at = tc._file_part(tc._read, full, r)
        for (srel, sfunc), (drel, dfunc) in edges:
            callers[(drel, dfunc)].add((srel, sfunc))
    seen, stack = {(rel, func)}, [(rel, func)]
    while stack:
        for c in callers.get(stack.pop(), ()):
            if c not in seen:
                seen.add(c)
                stack.append(c)
    return seen


def test_the_upstream_helper_tells_reachable_from_unreachable():
    """沙箱变异靠它区分「调用链传播」与「分不清来源的全红」：它若把谁都算上游，
    「不在上游的点被点名就算失败」就永远通过。拿两个已知的事实对一对。"""
    # _doc_env 调 doc_tools.build_env，build_env 一路用到 _res_boot：变异 _res_boot 会波及 _doc_env
    up = _upstream_of("doc/doc_tools.py", "_res_boot")
    assert ("harness/session.py", "_doc_env") in up
    assert ("doc/doc_tools.py", "build_env") in up
    # close / kill_proc 只调 revoke_token，不经过 _res_boot：不该被算进去
    assert ("harness/session.py", "close") not in up and ("harness/session.py", "kill_proc") not in up
    # start() 调 _doc_env
    assert ("harness/session.py", "start") in _upstream_of("harness/session.py", "_doc_env")
    assert ("harness/session.py", "start") not in _upstream_of("harness/session.py", "close")


@pytest.mark.parametrize("key", sorted(DEPS), ids=["%s:%s" % k[:2] for k in sorted(DEPS)])
def test_sandbox_p1_style_regression_lights_up_the_site(sandbox, roles, key):
    """把这一个依赖点的直接 import 改回查表（P1 式回退）：B1 与 B2 都必须红，且必须点名它。

    期望清单用**变异后**的源码算（B1：改回查表的那个点在「缺」的进程里没有提供者，
    理应查不到）；触发清单用**真实**源码的（B2：同一个触发器，在坏掉的代码上必须报）。
    这样红的原因才是「这个依赖点坏了」，而不是清单跟着代码一起变。

    连带红的点必须是变异点的调用链上游：一个依赖点坏了会沿调用链传播——变异
    doc_tools._res_boot，session._doc_env 的判别也红（build_env 抛异常、环境里没有令牌，
    正是 P1 在用户机器上的样子）。这是对的；要防的是「任何变异都让所有点红」那种分不清
    来源的全红，所以不在上游的点被点名就算失败。"""
    site, lack = DEPS[key]
    role = sorted(lack)[0]
    rel = site.rel
    src = (sandbox / "src" / rel).read_bytes().decode("utf-8")
    mut = _p1_regression(src, site)
    assert mut != src and "P1 式回退" in mut
    # 内存注入读的是 utf-8-sig、锚点按 LF 写：给它的是去掉 BOM、归一成 LF 的全文
    rf = _inject(rel, src.lstrip("\ufeff").replace("\r\n", "\n"),
                 mut.lstrip("\ufeff").replace("\r\n", "\n"))
    b1_mut = BH.b1_plan(read_fn=rf)
    plan = RUN.behavior_plan()
    with _patched(sandbox, rel, mut):
        res = _run(role, sandbox.parent, src_root=sandbox, tag="-p1-%s" % key[1], probes=(),
                   behavior={"b1": b1_mut[role], "b2": plan[role]["b2"]})
    _gate(res)                                     # 子进程正常起、闸门有效：红的是行为
    assert os.path.normcase(res["root"]) == os.path.normcase(os.path.realpath(str(sandbox)))
    root_of = {r: res["_root"] for r in ROLES}
    bad1 = check_b1({role: res["behavior"]["b1"]}, {role: b1_mut[role]})
    bad2 = check_b2({role: res["behavior"]["b2"]}, {role: plan[role]["b2"]}, root_of=root_of)
    dom, sub = key[2].split(".")[1:3]
    assert bad1 and all(("%s/%s" % (dom, sub)) in t for _k, t in bad1), "B1 没有点名这个点：\n" + _fmt(bad1)
    named = named_points(bad2, plan[role]["b2"])
    assert key in named, "B2 没有点名这个点：\n" + _fmt(bad2)
    up = _upstream_of(key[0], key[1])
    strays = sorted(p for p in named if p != key and (p[0], p[1]) not in up)
    assert not strays, "B2 点名了不在变异点调用链上游的点——变异不局部：%r\n%s" % (strays, _fmt(bad2))
    assert _kinds(bad1) == {"B1"} and _kinds(bad2) == {"B2"}
    # 对照：同一份触发清单拿到没变异的真实报告上是干净的
    assert check_b2(_b2(roles), {role: plan[role]["b2"]}, root_of={r: roles[r]["_root"] for r in ROLES}) == []
