# -*- coding: utf-8 -*-
"""行为链的清单（角色化测试第 3 层）：从源码扫出「要验什么」，只产清单、不下结论。

设计：docs/设计_角色化测试_2026-12-04.md 第三节。第 1 层证明了「能力表是对的」；
审计 P1 的教训是表对了行为也会错——所以这一层在真实进程里真去查表、真去调用。

扫描器与调用图**复用 tests/test_capability.py**（进程沿调用链传播，与静态守卫同一
口径），这里不另写一套；比对与用例在 tests/test_role_behavior.py。

三类清单：

- 跨进程直接依赖点 ``cross_process_deps``：函数内的域间直接 import，且导入点所在的
  函数会跑进「目标子模块默认不加载」的进程。P1 的同款风险面。
- 登记表 ``REG``：每个依赖点怎么触发、看哪个观察项、怎么判——本层**唯一的手写内容**，
  由 B3 钉着与扫描结果双向对上。
- 查表清单 ``b1_plan``：每个能力表消费点，在它可能执行的每个进程里查一次，并验该
  消费点实际调用的属性（属性名从消费点所在函数的 AST 取）。

清单由父进程算好、经 role_runner 下发；子进程里执行的是 tests/helpers/role_triggers.py。
"""
import ast
import collections
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CAPABILITY_TEST = os.path.join(ROOT, "tests", "test_capability.py")
OFFLOAD = ("main", "worker")       # offload 形态的两个进程；inline 下全部插件同进程，没有「缺」


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# 复用的扫描器：_scanned / _py_files / _node_targets / _is_cross_domain / _module_rel /
# _import_edges / _call_graph / scan_consumers / _dotted / CAP_CALLS / _MODULE / _SCRIPT
tc = load(CAPABILITY_TEST, "_test_capability_for_behavior")


def home_processes(rel):
    """目标子模块文件的「家」：默认挂载下它归哪个进程（与 tc._file_processes 同口径）。

    只修正 eventlog：它的插件声明 process="both"，而 _file_processes 的默认分支把整个域
    归 main——对查表守卫那是保守方向的误报（多报不漏报），放到这里会把 worker 里本来就
    加载着的模块算成「缺」。其余域照旧：harness 按 HOST_SIDE 清单拆、net 的 proxy 归
    worker、lanzi 归 worker。

    这是「按文件归属」的规则口径，不是「此刻 sys.modules 里有没有」：别拿实测的已加载
    模块来对它——分不清两类噪声。worker 的 sys.modules 里有 src.res.res_boot，是 proxy
    模块顶层调用 _bili_runtime_dir() 时靠那条直接 import 连带拉进来的，不是挂载带来的；
    res.fcpk 在 main 里默认没加载，只是延迟加载，同域同进程。能拿实测钉住的是能力那一侧
    （test_role_behavior.check_lack_side：缺的进程里能力表必须没有这个目标）。"""
    if rel.split("/")[0] == "eventlog":
        return frozenset(OFFLOAD)
    return frozenset(tc._file_processes(rel) or ())


class Site:
    """一个依赖点：某文件某函数内、对某个目标模块的全部 import 语句。"""

    def __init__(self, rel, func, target):
        self.rel, self.func, self.target = rel, func, target
        self.key = (rel, func, target)
        self.stmts = []            # ast.ImportFrom 节点
        self._ctx = None           # (owner_of, 该函数内的调用节点)

    def bind(self, tree, owner_of, calls):
        self._ctx = (owner_of, [c for c in calls if owner_of[id(c)] == self.func])

    def edges(self):
        """[(绑定名, 目标模块, 目标属性或 None)]，只留指向本点目标模块的边。"""
        out = []
        for n in self.stmts:
            for e in tc._import_edges(n, self.rel):
                if e[1] == self.target:
                    out.append(e)
        return out

    def names(self):
        """该点从目标模块取的名字——哨兵要盯的就是它们。

        名字形态（``from src.A.B import x``）→ x；模块形态（``from src.A import B as C``）
        → 该函数内对 ``C.attr(...)`` **实际调用**过的 attr（只引用不调用的不算：
        ``except _dt.SyncRefused`` 这种类名引用没法透传，也不是「连上了」的证据）。
        模块被原样返回、不调任何属性的（doc_tools._res_boot）→ 空集，由行为判别管。"""
        out = set()
        for _bind, _mod, attr in self.edges():
            if attr is not None:
                out.add(attr)
        owner_of, calls = self._ctx
        aliases = {b for b, _m, a in self.edges() if a is None}
        for c in calls:
            f = c.func
            if (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                    and f.value.id in aliases):
                out.add(f.attr)
        return out


def inter_domain_sites(read_fn=None):
    """函数内的域间直接 import：{(文件, 函数, "src.域.子模块"): Site}。顶层的不算
    （那类由 test_capability 的 TOP_LEVEL_REQUIRED 管，不在这个进程里跑）。"""
    read_fn = read_fn or tc._read
    out = {}
    for full in tc._py_files():
        rel = os.path.relpath(full, tc.SRC).replace(os.sep, "/")
        if "/" not in rel or rel.split("/")[0] not in tc.BUSINESS:
            continue
        dom = rel.split("/")[0]
        tree, _p, owner_of, _f, _c, imports, calls, _n, _t = tc._scanned(read_fn, full)
        for n in imports:
            owner = owner_of[id(n)]
            if owner in (tc._MODULE, tc._SCRIPT):
                continue
            for mod in tc._node_targets(n, rel):
                cross = tc._is_cross_domain(mod, dom)
                if cross is None:
                    continue
                site = out.setdefault((rel, owner, mod), Site(rel, owner, mod))
                if site._ctx is None:
                    site.bind(tree, owner_of, calls)
                site.stmts.append(n)
    return out


def cross_process_deps(sites=None, procs=None, read_fn=None):
    """{(文件, 函数, 目标): (Site, 缺的进程集合)}——导入点所在函数会跑进目标子模块
    默认不加载的进程。``procs`` 给了就复用（调用图建一次要几秒）。"""
    sites = sites if sites is not None else inter_domain_sites(read_fn)
    if procs is None:
        procs = tc._call_graph(read_fn)[0]
    out = {}
    for key, site in sites.items():
        lack = frozenset(procs.get((site.rel, site.func), set()) - home_processes(tc._module_rel(site.target)))
        if lack:
            out[key] = (site, lack)
    return out


# ---------------------------------------------------------------- 登记表
# (文件, 函数, 目标模块) → 怎么触发（role_triggers.py 里的触发器名）、看哪个观察项、
# 怎么判（test_role_behavior.JUDGES 里的判别名）、要不要把目标名字截断成给定返回值。
#
# 每条都要写清「为什么是跨进程的」——这句话就是这一条存在的理由；哪天它不再成立
# （函数挪了进程、依赖改回查表），check_b3 会连着这条一起报出来。
#
# block：目标模块上的这个名字被截断——记命中、返回给定值、不调原函数。只在原函数有
# 不该在测试进程里发生的副作用时才写（写用户配置、起清理线程、重探外部命令）。
#
# lack：**目标域不在时**这个依赖点应有的降级（角色化测试第 4 层 D6，tests/test_role_degrade.py）。
# judge 是那边的判别名（LACK_JUDGES），why 写源码里的降级形态。每条都必须写：移走目标域
# 之后在真实进程里把这一点再调用一次，行为必须与登记的一致——域都在时这些保护分支
# 一次都不会走，坏没坏只有这里看得到。
#
# caller：依赖点「亲自调用」目标模块上那个名字的函数，缺省就是依赖点自己。依赖点返回一个
# 闭包、真正的调用发生在闭包里时写闭包名（运行期记的是调用帧的函数名，不是外层的）——
# 只是把「谁调的」如实登记，证据的强度不变：闭包名从调用者里抹掉照样报。
REG = collections.OrderedDict((
    (("doc/doc_tools.py", "_res_boot", "src.res.res_boot"), dict(
        trigger="t_doc_deps", item="res_boot", judge="module_returned",
        lack=dict(judge="returns_none", why="try/except ImportError → return None"),
        why="doc 域归主进程侧，worker 每条会话启动都经 session._doc_env 调到这里（审计 P1 本尊）")),
    (("doc/doc_tools.py", "_skills_repo", "src.harness.skills_repo"), dict(
        trigger="t_doc_deps", item="skills_repo", judge="module_returned",
        lack=dict(judge="returns_none", why="try/except ImportError → return None"),
        why="skills_repo 在 harness 的主进程侧清单里，调用它的却是 worker 的会话启动")),
    (("harness/session.py", "_doc_env", "src.doc.doc_tools"), dict(
        trigger="t_session_doc_chain", item="doc_env", judge="doc_env_token",
        lack=dict(judge="env_untouched", why="_dt = None → 整段跳过，env 原样返回、没有令牌"),
        why="harness 在 worker，doc 在主进程侧；这是 worker 每条新会话的必经之路")),
    (("harness/session.py", "kill_proc", "src.doc.doc_tools"), dict(
        trigger="t_session_doc_chain", item="kill", judge="token_revoked",
        lack=dict(judge="token_kept", why="except Exception: pass → 不撤令牌，_doc_token 也不清"
                                          "（它在 try 里、排在 revoke 之后；doc 不在时会话本来就拿不到令牌）"),
        why="同上：闲置回收 / 切模型杀进程后令牌必须跟着作废")),
    (("harness/session.py", "close", "src.doc.doc_tools"), dict(
        trigger="t_session_doc_chain", item="close", judge="token_revoked",
        lack=dict(judge="token_kept", why="同 kill_proc"),
        why="同上：会话关闭后令牌必须作废")),
    (("harness/session.py", "_doc_panel_hook", "src.doc.doc_tools"), dict(
        trigger="t_doc_panel_hook", item="panel_hook", judge="panel_hook",
        caller="panel_opener",          # 钩子返回的闭包：打开在监视线程里发生，调用的是它
        lack=dict(judge="panel_hook_off",
                  why="try/except ImportError → 返回空类型与 None，监视整块关闭"
                      "（doc_watch._enabled 为假，不建打开线程）"),
        why="harness 在 worker、doc 在主进程侧；文档监视要的类型集合与打开入口都从这里拿"
            "（AI 生成的文档必须在侧边栏打开——2026-12-04 用户令）")),
    (("net/proxy.py", "_bili_runtime_dir", "src.res.res_boot"), dict(
        trigger="t_proxy_deps", item="runtime_dir", judge="runtime_dir_inside",
        lack=dict(judge="empty_string", why="try/except ImportError → 返回空串 = 没有内置运行时"
                                           "（模块顶层 BILI_RUNTIME 跟着是空串）"),
        why="proxy 是 worker 侧模块，res_boot 在主进程侧；本函数在 proxy 的模块顶层就被调用")),
    (("net/proxy.py", "_detect_bili_cmd", "src.res.res_boot"), dict(
        trigger="t_proxy_deps", item="detect", judge="detect_consistent",
        lack=dict(judge="system_node_fallback", why="bili_ok = None → 内置运行时整段跳过，走系统 node 兜底"),
        why="同上：内置压缩引擎的判据在 res_boot 里，三处共用一份")),
    (("harness/claude_default.py", "_register_codegraph_mcp", "src.editor.nav_codegraph"), dict(
        trigger="t_codegraph_mcp", item=None, judge="none", block={"_cg_argv": []},
        lack=dict(judge="returns_empty_list", why="except ImportError → return []，与「未装」同款静默跳过"),
        why="harness 在 worker、editor 在主进程侧；_cg_argv 截断成「未装」，函数就此返回，"
            "不写 ~/.claude.json 与 settings.json")),
    (("harness/routes.py", "harness_upload", "src.res.data_hygiene"), dict(
        trigger="t_harness_upload", item=None, judge="upload_ok", block={"cleanup_throttled": None},
        lack=dict(judge="upload_ok", why="清理那一段 try/except Exception: pass——上传本身照常成功"),
        why="上传路由在 worker、清理在 res（主进程侧）。这一处坏掉时上传照样成功——"
            "清理被 except 吞掉，看返回值分不出来，只有哨兵命中分得出来")),
    (("editor/file_tree.py", "_project_roots", "src.harness.meta"), dict(
        trigger="t_project_roots", item=None, judge="roots_have_probe", block={"_meta_load": None},
        lack=dict(judge="returns_empty_list", why="except Exception: pass → 返回空列表"),
        why="editor 在主进程侧、会话元数据在 worker；_meta_load 截断成不重读盘，内存里的表就是数据源")),
    (("res/data_hygiene.py", "uploads_dir", "src.harness.consts"), dict(
        trigger="t_uploads_dir", item=None, judge="sentinel_dir",
        lack=dict(judge="state_dir_fallback", why="except ImportError → 自己拼 STATE_DIR/harness_uploads"),
        why="res 在主进程侧、上传目录的单一源在 worker 的 consts；降级分支拼出的路径与它同值，"
            "只有哨兵串分得出走的是哪条")),
    (("res/res_install.py", "_bili_reprobe", "src.net.proxy"), dict(
        trigger="t_bili_reprobe", item=None, judge="reprobe_refreshed", block={"bili_reprobe": False},
        lack=dict(judge="says_refresh_failed", why="except Exception → say 一句「压缩引擎检测刷新失败」"),
        why="资源安装器在主进程侧、被重探的 proxy 在 worker；bili_reprobe 截断，不重探")),
    # 积木 2.0 批 3：数据目录迁移的模块补绑从 server.py 下沉进 data_routes.py。
    # 7 个目标全是 worker 侧模块（main 进程默认不加载），迁移函数逐条 try/except
    # ImportError——域不在时该条补绑跳过、迁移照常成功（worker 靠 manage_restart
    # 重拉的新进程自己读新 config）。七个点共用一次触发（t_data_migrate_rebind）。
    (("res/data_routes.py", "_do_data_dir_migrate", "src.harness.consts"), dict(
        trigger="t_data_migrate_rebind", item=None, judge="migrate_rebind",
        lack=dict(judge="migrate_rebind", why="except ImportError → 该条补绑跳过；迁移照常成功"),
        why="consts 是 _UPLOAD_DIR 的源头；补绑失败 = 上传目录写回旧位置（数据精神分裂）")),
    (("res/data_routes.py", "_do_data_dir_migrate", "src.harness.meta"), dict(
        trigger="t_data_migrate_rebind", item=None, judge="migrate_rebind",
        lack=dict(judge="migrate_rebind", why="同上：会话元数据按值固化，漏绑 = 记账写旧目录"),
        why="meta._META_FILE 漏绑时更新检测/卸载对账失效（a636 P2-14 同款）")),
    (("res/data_routes.py", "_do_data_dir_migrate", "src.harness.routes"), dict(
        trigger="t_data_migrate_rebind", item=None, judge="migrate_rebind",
        lack=dict(judge="migrate_rebind", why="同上：routes 的本地绑定在 consts 源头 patch 之外"),
        why="routes._UPLOAD_DIR / _SKILL_ZH_FILE 是按值导入的真正写端（复审 N1）")),
    (("res/data_routes.py", "_do_data_dir_migrate", "src.lanzi.state"), dict(
        trigger="t_data_migrate_rebind", item=None, judge="migrate_rebind",
        lack=dict(judge="migrate_rebind", why="同上：凭据/登录标记路径按值固化"),
        why="a672：lanzi 凭据路径必须随迁移同步，inline 形态靠它")),
    (("res/data_routes.py", "_do_data_dir_migrate", "src.lanzi.bot"), dict(
        trigger="t_data_migrate_rebind", item=None, judge="migrate_rebind",
        lack=dict(judge="migrate_rebind", why="同上"),
        why="a672：机器人会话路径随迁移同步")),
    (("res/data_routes.py", "_do_data_dir_migrate", "src.net.proxy"), dict(
        trigger="t_data_migrate_rebind", item=None, judge="migrate_rebind",
        lack=dict(judge="migrate_rebind", why="同上：代理状态文件按值固化"),
        why="a238 P1-4：迁移后写回复活的旧目录 = 数据精神分裂")),
    (("res/data_routes.py", "_do_data_dir_migrate", "src.net.proxy_usage"), dict(
        trigger="t_data_migrate_rebind", item=None, judge="migrate_rebind",
        lack=dict(judge="migrate_rebind", why="同上"),
        why="a238 P1-4 同款：额度账本路径随迁移同步")),
))


def lookup_attrs(rel, ln, read_fn=None):
    """消费点（capability.lookup / require 的调用）所在函数里，对查表结果实际取用的属性名。"""
    full = os.path.join(tc.SRC, *rel.split("/"))
    tree, parent, owner_of, _f, _c, imports, calls, _n, _t = tc._scanned(read_fn or tc._read, full)
    # 与 tc.scan_consumers 同口径地认「查表调用」：`x.lookup(..)`，或者直接导入的
    # `from src.core.capability import lookup as y` 之后的 `y(..)`（别名任意）
    direct = {al.asname or al.name for n in imports if isinstance(n, ast.ImportFrom)
              and n.module == "src.core.capability" for al in n.names if al.name in tc.CAP_CALLS}
    node = next((c for c in calls if c.lineno == ln
                 and (tc._dotted(c.func) or "").split(".")[-1] in set(tc.CAP_CALLS) | direct), None)
    assert node is not None, "src/%s:%d 不是查表调用" % (rel, ln)
    bound, direct = set(), set()
    p = parent.get(id(node))
    if isinstance(p, ast.Assign) and p.value is node:
        for t in p.targets:
            bound.update(e.id for e in (t.elts if isinstance(t, ast.Tuple) else [t]) if isinstance(e, ast.Name))
    elif isinstance(p, ast.AnnAssign) and p.value is node and isinstance(p.target, ast.Name):
        bound.add(p.target.id)
    elif isinstance(p, ast.Attribute) and p.value is node:       # cap.lookup(..).foo(...)
        direct.add(p.attr)
    elif isinstance(p, ast.withitem) and p.context_expr is node and isinstance(p.optional_vars, ast.Name):
        bound.add(p.optional_vars.id)
    owner = owner_of[id(node)]
    out = set(direct)
    for n in ast.walk(tree):
        if (isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                and n.value.id in bound and owner_of.get(id(n)) == owner):
            out.add(n.attr)
    return out


def b1_plan(sites=None, procs=None, read_fn=None):
    """{进程: [{"dom", "mod", "attrs"}]}：每个消费点在它可能执行的每个进程里查一次。
    inline 一并查——那个形态下全部插件同进程，查不到就是挂载出了问题。"""
    if sites is None:
        _u, sites, _problems = tc.scan_consumers(read_fn)
    if procs is None:
        procs, func_at = tc._call_graph(read_fn)
    else:
        func_at = tc._call_graph(read_fn)[1]
    plan = {role: collections.defaultdict(set) for role in OFFLOAD + ("inline",)}
    for rel, ln, dom, mod in sites:
        func = func_at.get((rel, ln), tc._MODULE)
        attrs = lookup_attrs(rel, ln, read_fn)
        for role in sorted(procs.get((rel, func), set())) + ["inline"]:
            plan[role]["%s/%s" % (dom, mod)].update(attrs)
    return {role: [dict(dom=k.split("/")[0], mod=k.split("/")[1], attrs=sorted(v))
                   for k, v in sorted(d.items())] for role, d in plan.items()}


def b2_plan(deps, reg=None):
    """{进程: [触发器条目]}：每个依赖点在「缺」的那个进程里，由登记的触发器触发一次。
    同一进程里同一个触发器只出一条（多个点共用一次触发的观察值）。

    条目：{"trigger": 名, "points": [{file, func, target, names}], "sentinels": [...]}。
    points 是这个触发器要验的依赖点，names 是每个点从目标模块取的名字（点分，
    "src.x.y:名" 的形式展开成 "src.x.y.名"）——证据要精确到「这个函数亲自调到了它」。
    sentinels 是合并后要换成记录器的名单，子进程只认这一项。"""
    reg = REG if reg is None else reg
    triggers = {role: collections.OrderedDict() for role in OFFLOAD}
    blocks = {}                        # (模块, 名字) → 截断返回值
    for (rel, func, target), (site, lack) in sorted(deps.items()):
        entry = reg.get((rel, func, target))
        if entry is None:
            continue                   # 没登记：由 check_b3 报，清单里不出它
        names = sorted(site.names())
        for name, val in (entry.get("block") or {}).items():
            blocks[(target, name)] = val
        for role in sorted(lack):
            if role not in triggers:
                continue
            t = triggers[role].setdefault(entry["trigger"], {"names": collections.defaultdict(set), "points": []})
            t["names"][target].update(names)
            t["points"].append({"file": rel, "func": func, "target": target,
                                "names": ["%s.%s" % (target, n) for n in names]})
    out = {}
    for role, d in triggers.items():
        out[role] = []
        for name, t in d.items():
            out[role].append({
                "trigger": name, "points": t["points"],
                "sentinels": [{"module": m, "names": sorted(ns),
                               "block": {n: blocks[(m, n)] for n in sorted(ns) if (m, n) in blocks}}
                              for m, ns in sorted(t["names"].items())]})
    return out


_CACHE = {}


def scan_all():
    """一次算齐（调用图建一次要几秒）：(全部函数内域间 import, 调用图进程集合, 消费点)。"""
    if "v" not in _CACHE:
        sites = inter_domain_sites()
        procs, _fa = tc._call_graph()
        _u, consumers, _p = tc.scan_consumers()
        _CACHE["v"] = (sites, procs, consumers)
    return _CACHE["v"]


def plan_all():
    """下发给三个角色的行为清单 {进程: {"b1": [...], "b2": [...]}}。"""
    sites, procs, consumers = scan_all()
    deps = cross_process_deps(sites=sites, procs=procs)
    b1 = b1_plan(sites=consumers, procs=procs)
    b2 = b2_plan(deps)
    return {role: {"b1": b1.get(role) or [], "b2": b2.get(role) or []}
            for role in OFFLOAD + ("inline",)}
