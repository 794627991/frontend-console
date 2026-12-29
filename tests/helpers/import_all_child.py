# -*- coding: utf-8 -*-
"""子进程：测试身份下真实导入 src 下全部模块，结果写成 JSON。

由 tests/test_backend_import_all.py 起动（``python tests/helpers/import_all_child.py
<结果文件>``）。argv[0] 落在 tests/ 下 → app_state 认作测试 → 锚点/数据目录/临时
文件全部隔离到工程 .temp\\；本文件开头把自报的路径一并写进结果，由父测试核对。

为什么在子进程里做：它会把 src.net.proxy 等全部真实导入，若在 pytest 进程内
做，会污染 sys.modules——test_lanzi_state 那类靠 sys.modules 替身的测试立刻
失效。也是唯一能验证 offload 形态的地方：conftest.py 设了 CLAUDE_INLINE=1，
pytest 进程里的 src.server 永远是 inline 形态。

顺序是刻意的：**先只导入 src.server**，记下它连带拖进了哪些 worker 专属模块
（offload 形态下应当一个都没有），再导入其余全部模块。
"""
import importlib
import importlib.util
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

# 入口脚本：导入期有启动期逻辑，不在测试里导入。每条都要写明理由，语法用
# 内存编译兜底（父测试还钉着「排除名单不许悄悄变长」）。
SKIP = {
    "src.main": "程序入口：导入期执行 _fc_decrypt()（解密前端资源进内存）等启动期逻辑",
    "src.worker_app": "worker 进程入口：顶层建进程级线程事件/锁，__main__ 时拉起服务",
    "src.build": "打包构建脚本：_ensure_fcpk_key() 会生成 gitignored 的资源包密钥文件",
    "src.harness.mcp_server": "MCP stdio 服务入口：__main__ 时接管标准流跑 stdio 循环",
}

# offload 形态（CLAUDE_OFFLOAD，v4.0.0 串口卡顿根治）下只该活在 worker 进程的模块。
# 2026-12-02 后端全部模块化后 harness / lanzi 整域按前缀算，减去「主进程侧」的模块：
#   · 纯声明的包外壳（空壳 __init__ 不带前缀点、不会命中；plugin 是 registry.discover
#     在主进程也会 import 的声明，零业务逻辑）；
#   · harness 里在主进程跑的模块（用户令「没有 claude」：Claude 接入七模块并入
#     harness，其中 AI 浏览器 / CDP 闸门 / 安装原语随 harness-browser 插件在主进程
#     挂载；claude_conn / claude_sessions / mcp_server / skills_repo / snip / version
#     是主进程按需加载的能力模块——路由在 server.py，函数内延迟导入）。
# 减不掉的就是 worker 专属：会话引擎（routes / session / consts / v4* / subagent_* …）
# 与 claude_default（harness-config 插件，worker 角色）。
WORKER_ONLY_EXACT = ("src.net.proxy", "src.net.proxy_usage")
WORKER_ONLY_PREFIX = ("src.harness.", "src.lanzi.")
HOST_SIDE = frozenset({
    "src.harness.plugin", "src.lanzi.plugin",                 # 纯声明
    "src.harness.ai_browser", "src.harness.ai_browser_refs", "src.harness.proc_tree",     # harness-browser 插件（main）
    # browser_script 的后端三样：脚本驱动的子包、定位引擎（都没有路由，跟着 ai_browser 在主进程）
    "src.harness.ai_browser_script", "src.harness.ai_browser_script.driver",
    "src.harness.ai_browser_locators",
    "src.harness.ai_term", "src.harness.mcp_script",
    "src.harness.devtools_cdp",
    "src.harness.claude_setup",
    "src.harness.claude_conn", "src.harness.claude_sessions", "src.harness.mcp_server",
    "src.harness.skills_repo", "src.harness.snip", "src.harness.version",
    # 积木 2.0 批 3：server.py 下沉进 harness-browser 的三个路由模块
    "src.harness.skills_routes", "src.harness.snip_routes", "src.harness.mcp_routes",
})


def worker_only_loaded(modules):
    """已加载的 worker 专属模块（判定的正反面自检见 test_backend_import_all）。"""
    return {m for m in modules
            if m in WORKER_ONLY_EXACT
            or (m.startswith(WORKER_ONLY_PREFIX) and m not in HOST_SIDE)}


def module_path(name):
    rel = name.split(".")[1:]
    for cand in (os.path.join(ROOT, "src", *rel) + ".py",
                 os.path.join(ROOT, "src", *rel, "__init__.py")):
        if os.path.isfile(cand):
            return cand
    return None


def all_modules():
    src = os.path.join(ROOT, "src")
    out = set()
    for dp, ds, fs in os.walk(src):
        ds[:] = sorted(d for d in ds if d != "__pycache__")
        for f in sorted(fs):
            if f.endswith(".py"):
                name = "src." + os.path.relpath(os.path.join(dp, f), src)[:-3]
                name = name.replace(os.sep, ".")
                out.add(name[:-len(".__init__")] if name.endswith(".__init__") else name)
    return sorted(out)


def _cleanup_own_sandboxes(st):
    """退出前清掉本进程自己的沙箱。

    结尾是 os._exit，atexit 不执行——app_state 注册的「退出即清」不会跑，每跑
    一次就在 .temp 留一个 tmp_<进程号>。只清名字带**本进程号**的：从父进程
    （pytest）继承来的沙箱是父进程的，由父进程退出时清。
    """
    me = str(os.getpid())
    for env in ("TMPDIR", "FC_STATE_DIR"):
        path = os.environ.get(env)
        if path and os.path.basename(path) in ("tmp_" + me, "fc_test_state_" + me):
            try:
                st._fc_test_rmtree(path)
            except Exception:
                pass


def main(out_path, gates=None):
    """gates：role_child.py 的模块对象（真实子进程里由 __main__ 按路径加载并装上闸门之后
    传进来）。它带着外部命令闸门、网络闸门与自检的结果；没有它（单测直接调 main）就
    不自报那几项。"""
    res = {"pid": os.getpid(), "argv0": sys.argv[0], "ok": [], "failed": [],
           "compiled_only": {}, "skipped": {}}
    code = 1
    st = None
    try:
        import src.app_state as st
        res.update(isolated=bool(st.FC_TEST_ISOLATED),
                   state_dir=os.environ.get("FC_STATE_DIR"),
                   tmpdir=tempfile.gettempdir(),
                   data_dir=st.DATA_DIR, home_dir=st.HOME_DIR, config_file=st.CONFIG_FILE,
                   user_home=os.path.expanduser("~"))
        if not res["isolated"]:
            res["aborted"] = "非测试身份——未导入任何业务模块"
        else:
            # ① 先只导入 server，看它连带拖进了什么（导入前后各取一次快照相减：
            #    app_state 自己的导入不能算到 server 头上）
            before = worker_only_loaded(sys.modules)
            srv = importlib.import_module("src.server")
            res["server_offload"] = bool(srv.CLAUDE_OFFLOAD)
            res["server_blueprints"] = sorted(srv.app.blueprints)
            res["mounted_plugins"] = sorted(
                getattr(srv.app, "extensions", {}).get("fc_plugins", set()))
            res["worker_only_loaded_before_server"] = sorted(before)
            res["server_dragged_worker_only"] = sorted(
                worker_only_loaded(sys.modules) - before)
            # ② 其余全部模块逐个真实导入
            for name in all_modules():
                if name in SKIP:
                    res["skipped"][name] = SKIP[name]
                    path = module_path(name)
                    try:
                        with open(path, encoding="utf-8-sig") as f:
                            compile(f.read(), path, "exec")
                        res["compiled_only"][name] = True
                    except Exception as e:           # 语法错误：没有理由放过
                        res["compiled_only"][name] = "%s: %s" % (type(e).__name__, e)
                    continue
                try:
                    importlib.import_module(name)
                    res["ok"].append(name)
                except BaseException as e:           # 任何形式的失败都要报出来，不让子进程静默死掉
                    res["failed"].append([name, type(e).__name__, str(e)[:400]])
            if not res["failed"] and all(v is True for v in res["compiled_only"].values()):
                code = 0
    except BaseException as e:
        res["crashed"] = [type(e).__name__, str(e)[:400]]
    finally:
        if gates is not None:
            # 行为之后再自检一次（同 role_child）：被拦的清单与自检结果一并自报，父测试核对
            try:
                gates.SELFTEST["after"] = gates._gate_selftest()
            except BaseException as e:
                gates.SELFTEST["after"] = ["自检没跑完：%s: %s" % (type(e).__name__, e)]
            res["gate_selftest"] = {k: (list(v) if v is not None else ["没有执行到"])
                                    for k, v in gates.SELFTEST.items()}
            res["blocked"] = [list(x) for x in gates.BLOCKED]
            res["net_blocked"] = [list(x) for x in gates.NET_BLOCKED]
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=1)
        finally:
            if st is not None:
                _cleanup_own_sandboxes(st)
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(code)          # 强制退出：不让某个模块留下的非 daemon 线程挂住测试


def _load_gates():
    """按路径取同目录 role_child.py 的闸门（那个文件的模块顶层没有副作用）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("_role_child_gates", os.path.join(here, "role_child.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("用法：python tests/helpers/import_all_child.py <结果文件路径>", file=sys.stderr)
        sys.exit(2)
    # 导入全部后端模块会连带触发模块顶层的外部命令与网络探测（harness/version.py 的
    # git log、proxy 的 node 探测、update_server 的本机地址探测……）。这个子进程与
    # role_child 一样不许拉起用户机器上的命令、不许联网——装同一套闸门
    gates = _load_gates()
    gates._install_gates()
    gates.SELFTEST["before"] = gates._gate_selftest()
    main(sys.argv[1], gates)
