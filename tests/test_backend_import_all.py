# -*- coding: utf-8 -*-
"""真实导入全部后端模块（2026-12-02 全盘模块化·搬家守卫）。

抓什么：模块搬进子包后，AST/正则扫描看不出的导入错误——上一版扫描漏了
`from . import app_state` 这类「上一级包」相对导入（搬进 src/term/ 后 `.` 指向
变了），一导入就 ImportError。以后每搬一个域，这里自动覆盖。

怎么做：起子进程 tests/helpers/import_all_child.py（测试身份，隔离到工程
.temp\\），子进程**自报**路径，父测试核对自报的路径确实都在沙箱内——不靠
推断（AGENTS.md：隔离是否生效，要由被测进程自己报告它看到的路径来证明）。

子进程先只导入 src.server 并记录它拖进了哪些 worker 专属模块：conftest.py 设了
CLAUDE_INLINE=1，pytest 进程里的 server 永远是 inline 形态——「offload 形态下
主进程不挂 proxy」只能在子进程里验证，否则那条断言是永远不执行的死分支。
"""
import importlib.util
import json
import os
import subprocess
import sys

# AGENTS.md：起子进程的测试文件要在顶部显式设血缘标记（子进程以 tests/ 下的
# 脚本运行，本身已会被认作测试；这里是第二道，不依赖那一条判定对不对）
os.environ.setdefault("FC_TEST_CHILD", "1")

import pytest  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHILD = os.path.join(ROOT, "tests", "helpers", "import_all_child.py")
ROLE_CHILD = os.path.join(ROOT, "tests", "helpers", "role_child.py")
TEMP_ROOT = os.environ.get("FC_TEST_TMP") or os.path.join(ROOT, ".temp")


def _load(path, name):
    """按路径加载一个文件取它的东西（不依赖 pytest 的 import 模式）。"""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# 在插件 setup 里注册、不在 blueprints 里声明的蓝图：登记在 role_child.py，与
# tests/test_role_smoke.py 共用一份，不各写各的
SETUP_REGISTERED = _load(ROLE_CHILD, "_role_child").SETUP_REGISTERED


def worker_only_blueprints():
    """worker 专属蓝图 = process="worker" 的插件声明的全部蓝图（从声明推导）。

    清单不手写——手写的那份只有 5 个名字，新增 / 改名一个蓝图它不会跟着变。
    做成函数而不是模块级常量：推导要解析 worker 蓝图的引用（真实导入 proxy 等），
    放在模块顶层会在 pytest **收集阶段**就把它们拖进每个会话。"""
    from src.core.registry import load_all
    return {bp.name for p in load_all(process="worker") if p.process == "worker"
            for bp in p.all_blueprints()}


def main_side_blueprints():
    """主进程侧应有的蓝图 = main / both 插件声明的全部蓝图 + 在 setup 里注册的例外。"""
    from src.core.registry import load_all
    return ({bp.name for p in load_all(process="main") for bp in p.all_blueprints()}
            | set(SETUP_REGISTERED))


def _inside(root, path):
    """path 是 root 本身或在 root 之下。两边都先解析——realpath：root 或 path 若是
    指向别处（比如 C 盘）的联结点，只比字符串看不出来；大小写按本平台归一。
    自检见 test_inside_is_a_real_comparison（tests/helpers/role_runner.py 复用它）。"""
    root = os.path.normcase(os.path.realpath(os.path.abspath(root)))
    path = os.path.normcase(os.path.realpath(os.path.abspath(path)))
    return path == root or path.startswith(root + os.sep)


def test_inside_is_a_real_comparison():
    # 反向自检（AGENTS.md 铁律 3）：比对函数先证明它会报「不同」
    assert _inside(ROOT, ROOT)
    assert _inside(ROOT, os.path.join(ROOT, "x", "y"))
    assert not _inside(ROOT, ROOT + "_sibling")          # 前缀相同但不是子路径
    assert not _inside(ROOT, os.path.join(os.path.dirname(ROOT), "elsewhere"))
    assert not _inside(os.path.join(ROOT, ".temp"), ROOT)
    # realpath：拿一个确实指向别处的名字比一次（当前目录的 ~ 短名形态 8.3 也算别名的
    # 一种——解析之后必须落回同一个地方；解析不了的写法不能把「在外」判成「在内」）
    short = os.path.join(ROOT, ".temp", "..", ".")
    assert os.path.normcase(os.path.realpath(short)) == os.path.normcase(os.path.realpath(ROOT))
    assert not _inside(os.path.join(ROOT, ".temp"), short)


def _runner():
    """按路径加载角色化测试的启动器（夹具里才加载，不放模块顶层：role_runner 顶层会
    按路径加载**本文件**取 _inside——互相在顶层加载就递归了）。"""
    return _load(os.path.join(ROOT, "tests", "helpers", "role_runner.py"), "_role_runner_for_import_all")


@pytest.fixture(scope="module")
def child(tmp_path_factory):
    box = tmp_path_factory.mktemp("import_all")
    out = box / "result.json"
    home = box / "home"                  # expanduser 不受测试隔离管：家目录指进沙箱
    home.mkdir()
    rr = _runner()
    # 环境走与角色子进程**同一个**启动器：它剥掉 FC_STATE_DIR（不剥的话 app_state 的
    # 测试隔离对「已设的」尊重不改，子进程就与 pytest 父进程共用一个数据目录）与壳
    # 注入的实例身份变量，把家目录指进沙箱，并以不弹控制台窗口的方式起
    cp = subprocess.run(
        [sys.executable, CHILD, str(out)], cwd=ROOT, env=rr.child_env(home, "main", None),
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=420,
        creationflags=rr.NO_WINDOW)
    if not out.is_file():
        pytest.fail("子进程没有写出结果（exit=%s）\n--- stdout ---\n%s\n--- stderr ---\n%s"
                    % (cp.returncode, cp.stdout[-1500:], cp.stderr[-2500:]))
    res = json.loads(out.read_text(encoding="utf-8"))
    res["_returncode"] = cp.returncode
    res["_stderr_tail"] = cp.stderr[-2500:]
    res["_home"] = str(home)
    return res


def test_child_reports_isolation_and_it_really_is_in_the_sandbox(child):
    assert child.get("isolated") is True, child
    for key in ("state_dir", "tmpdir", "data_dir", "home_dir", "config_file", "user_home"):
        val = child.get(key)
        assert val, "子进程没有自报 %s" % key
        assert _inside(TEMP_ROOT, val), "%s 不在沙箱 %s 内：%r" % (key, TEMP_ROOT, val)
        assert not os.path.normcase(val).startswith("c:"), (
            "%s 落在 C 盘（2026-11-26 用户令：不允许在 C 盘跑任何测试）：%r" % (key, val))
    # 经 expanduser 找用户目录的代码（技能目录、settings.json、.claude.json）落不到真实的
    # C:\Users\<用户>：子进程看到的「家」就是启动器指进沙箱的那个
    assert os.path.normcase(child["user_home"]) == os.path.normcase(child["_home"]), child["user_home"]
    # 与角色子进程同一个口径（role_runner.check_self_report）：六项齐全，且数据目录是它
    # **自己的**沙箱 fc_test_state_<它的进程号>——不是从 pytest 父进程继承来的那一个
    assert _runner().check_self_report(child, root=TEMP_ROOT) == [], child
    parent = os.environ.get("FC_STATE_DIR")
    assert parent, "pytest 父进程自己不在测试隔离里（FC_STATE_DIR 没设）"
    assert os.path.normcase(child["state_dir"]) != os.path.normcase(parent), (
        "子进程沿用了父进程的数据目录 %s——启动器没有剥掉 FC_STATE_DIR" % parent)
    assert os.path.basename(os.path.normpath(child["state_dir"])) == "fc_test_state_%d" % child["pid"]


def test_the_child_self_report_check_goes_red_on_an_inherited_sandbox(child):
    """比对函数的反向自检：拿「沿用了父进程沙箱」的报告喂进去必须报——它只查「在
    沙箱内、不在 C 盘」的话，共用数据目录那种最常见的不隔离恰好查得出来。"""
    rr = _runner()
    assert rr.check_self_report(child) == []                           # 对照：原样不报
    inherited = dict(child, state_dir=os.environ["FC_STATE_DIR"])
    bad = rr.check_self_report(inherited)
    assert any("不是本进程自己的沙箱" in b for b in bad), bad
    missing = dict(child)
    missing.pop("user_home")
    assert any("没有自报 user_home" in b for b in rr.check_self_report(missing))
    outside = dict(child, config_file=r"C:\Users\somebody\AppData\Roaming\x\config.json")
    # 「不在沙箱内」与「落在 C 盘」二选一地报：前者先命中（后者只在 FC_TEST_TMP 自己
    # 指到 C 盘、路径「在根内」时才会出现）
    assert any("config_file" in b and "不在沙箱" in b for b in rr.check_self_report(outside))


def test_child_ran_no_external_command_and_made_no_connection(child):
    """导入全部后端模块的那个子进程与角色子进程同一个口径：外部命令闸门、网络闸门都
    装上了、自检通过、清单为空。导入期顺手跑的 git log / node 探测 / 本机地址探测由
    闸门拦下——「清单为空」只有在自检通过时才是结论。"""
    st = child.get("gate_selftest")
    assert isinstance(st, dict) and set(st) == {"before", "after"}, (
        "子进程没有自报闸门自检：%r" % (st,))
    assert st["before"] == [] and st["after"] == [], st
    assert child.get("blocked") is not None and child.get("net_blocked") is not None, (
        "子进程没有自报 blocked / net_blocked：%r %r" % (child.get("blocked"), child.get("net_blocked")))
    assert child["blocked"] == [] and child["net_blocked"] == [], (
        "子进程想拉起外部命令 / 联网（已被闸门拦下、没有真跑）：\n  %s\n  %s"
        % ("\n  ".join("%s %s\n      现场：%s" % tuple(x) for x in child["blocked"]),
           "\n  ".join("%s %s\n      现场：%s" % tuple(x) for x in child["net_blocked"])))


def test_every_backend_module_really_imports(child):
    assert not child.get("aborted"), child
    assert not child.get("crashed"), child
    assert child["_returncode"] == 0, (
        "子进程退出码 %s\nstderr 尾部：\n%s" % (child["_returncode"], child["_stderr_tail"]))
    assert len(child["ok"]) >= 80, len(child["ok"])       # 空转自检：src 远不止这些
    assert child["failed"] == [], "\n".join("%s: %s: %s" % tuple(f) for f in child["failed"])
    # 后端全部模块化（2026-12-02）：每个已接入域的关键模块、以及自 src 根归位的
    # 文件都真实导入过——延迟导入写错会被 try/except 吞掉，只有真导入能暴露
    for name in (
            "src.core.plugin", "src.core.registry", "src.core.backend_log", "src.core.log_index",
            "src.vcs.api", "src.vcs.remote",
            "src.term.base_conn", "src.term.shell_conn",
            "src.net.tftp", "src.net.httpfile", "src.net.web_proxy", "src.net.web_tabs",
            "src.net.downloads",
            "src.net.proxy", "src.net.proxy_core", "src.net.proxy_usage",
            "src.doc.doc_api", "src.doc.doc_store", "src.doc.doc_tools", "src.doc.doc_anchor",
            "src.editor.editor_files", "src.editor.file_tree", "src.editor.nav_api",
            "src.editor.nav_index", "src.editor.nav_codegraph",
            "src.res.res_api", "src.res.res_boot", "src.res.res_install", "src.res.fcpk",
            "src.res.data_hygiene", "src.res.deps_bootstrap",
            "src.sys.updater", "src.sys.update_server", "src.sys.file_assoc",
            "src.sys.secure_boot", "src.sys.cred_mirror",
            "src.harness.ai_browser", "src.harness.ai_browser_refs", "src.harness.proc_tree", "src.harness.devtools_cdp", "src.harness.claude_default",
            "src.harness.claude_conn", "src.harness.claude_sessions",    # mcp_server 在 SKIP（子进程入口）
            "src.harness.version", "src.harness.routes", "src.harness.session",
            "src.harness.skills_repo", "src.harness.snip",
            "src.lanzi.bot", "src.lanzi.routes", "src.lanzi.api",
            "src.eventlog.store", "src.eventlog.log", "src.eventlog.types",
    ):
        assert name in child["ok"], name


def test_skipped_entry_scripts_are_few_and_at_least_compile(child):
    """排除名单不许悄悄变长：入口脚本不导入可以，但必须语法正确、且屈指可数。"""
    compiled = child["compiled_only"]
    assert 1 <= len(compiled) <= 6, compiled
    assert set(compiled) == set(child["skipped"]), (compiled, child["skipped"])
    bad = {k: v for k, v in compiled.items() if v is not True}
    assert not bad, bad


def test_offload_form_main_process_mounts_main_side_only(child):
    assert child["server_offload"] is True, "子进程应跑在 offload 形态（没摘掉 CLAUDE_INLINE？）"
    bps = set(child["server_blueprints"])
    worker_only = worker_only_blueprints()
    main_side = main_side_blueprints()
    # 空转自检：两份推导出来的清单都非空、且互不重叠（offload 形态下 main 与 worker
    # 各挂各的蓝图）——任何一份推空了，下面两条断言就有一条恒真
    assert worker_only and main_side, (sorted(worker_only), sorted(main_side))
    assert not (worker_only & main_side), sorted(worker_only & main_side)
    assert not (worker_only & bps), "offload 形态主进程挂了 worker 专属蓝图：%s" % (
        sorted(worker_only & bps))
    assert main_side <= bps, sorted(main_side - bps)
    # 挂载集合恰好等于 main 角色的声明（不多不少）——不只是「含该含的」
    from src.core.registry import load_all
    assert set(child["mounted_plugins"]) == {p.name for p in load_all(process="main")}


def test_offload_form_importing_server_drags_in_no_worker_only_module(child):
    """进程隔离的事实面：主进程导入 src.server 不得连带导入 proxy / harness / lanzi。

    蓝图没挂只说明「没注册」，不代表「没加载」——这里看的是 sys.modules。
    """
    assert child["server_dragged_worker_only"] == [], (
        "导入 src.server 把 worker 专属模块拖进了主进程：%s"
        % child["server_dragged_worker_only"])


def test_worker_only_predicate_is_real():
    """「worker 专属」判定函数的正反面自检（AGENTS.md 铁律 3：比对函数先证明它会
    报「不同」）。判定写错名字 = 豁免永远不命中（守卫误报）或 worker 模块被当成
    主进程侧（守卫漏报）——拿已知该算 / 已知不该算的各比一次，并要求豁免清单里
    的每个名字都是真实模块。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_import_all_child", CHILD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    judge = mod.worker_only_loaded
    # 正面：会话引擎与 worker 角色的模块必须算 worker 专属
    must = {"src.net.proxy", "src.net.proxy_usage",
            "src.harness.routes", "src.harness.session", "src.harness.consts",
            "src.harness.lifecycle", "src.harness.subagent_watch", "src.harness.v4feed",
            "src.harness.v4hub", "src.harness.v4proto", "src.harness.subagent_projection",
            "src.harness.claude_default",
            "src.lanzi.bot", "src.lanzi.routes", "src.lanzi.state", "src.lanzi.api"}
    assert judge(must) == must, sorted(must - judge(must))
    # 反面：包外壳、纯声明、主进程侧模块、别的域——一个都不许算
    host = {"src.harness", "src.lanzi", "src.harness.plugin", "src.lanzi.plugin",
            "src.harness.ai_browser", "src.harness.ai_browser_refs", "src.harness.proc_tree", "src.harness.devtools_cdp", "src.harness.claude_setup",
            "src.harness.claude_conn", "src.harness.claude_sessions", "src.harness.mcp_server",
            "src.harness.skills_repo", "src.harness.snip", "src.harness.version",
            "src.eventlog.store", "src.server", "src.net.downloads", "src.app_state",
            "src.core.registry"}
    assert not judge(host), sorted(judge(host))
    # 豁免清单里的每个名字都必须是真实模块（写错名字 = 豁免失效）
    for name in sorted(mod.HOST_SIDE):
        assert mod.module_path(name), "HOST_SIDE 里的 %s 不是真实模块" % name
    # harness 域里的每个模块要么在豁免清单、要么被判成 worker 专属——不许有第三态
    harness_dir = os.path.join(ROOT, "src", "harness")
    every = {"src.harness." + f[:-3] for f in os.listdir(harness_dir)
             if f.endswith(".py") and f != "__init__.py"}
    assert every, "空转自检：没扫到 harness 的模块"
    for name in every:
        assert (name in mod.HOST_SIDE) == (name not in judge({name})), name
