# -*- coding: utf-8 -*-
"""父进程侧的角色子进程启动器：起一个真实入口的子进程、核对它自报的隔离、收它的报告。

角色化测试共用——tests/test_role_smoke.py（结构不变式）、tests/test_role_routes.py
（URL 归属）……：三个角色各起一次，结果由 tests/conftest.py 的会话级夹具
``role_results`` 在整次 pytest 里缓存；变异用例要从沙箱副本导入时经
``run(role, workdir, src_root=…)`` 另起。设计：docs/设计历史/设计_角色化测试_2026-12-04.md。

与子进程入口 tests/helpers/role_child.py 的分工：这边备环境、起进程、核对自报；
那边走真实入口、报事实。两边都按路径加载、不依赖 pytest 的 import 模式。
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHILD = os.path.join(ROOT, "tests", "helpers", "role_child.py")
IMPORT_ALL_TEST = os.path.join(ROOT, "tests", "test_backend_import_all.py")
TEMP_ROOT = os.environ.get("FC_TEST_TMP") or os.path.join(ROOT, ".temp")
BEHAVIOR = os.path.join(ROOT, "tests", "helpers", "role_behavior.py")
ROLES = ("main", "worker", "inline")
CHILD_TIMEOUT = 420          # 沿用 test_backend_import_all.py

# 探活清单是手写的，但每条都必须在 app.url_map 里（路径写错不会被「404 也算探过」
# 放过）。只收只读接口；worker 的 SSE 长连接不放进清单。
#
# 「只读」不等于「不执行外部命令」：这里的 /api/resources/status 从第 1 层起就真跑着
# res_boot.probe_claude（git --version 与用户全局 npm 目录下的 claude.exe --version），
# 而探活计时只量接口耗时、谁也没看见——直到 role_child 的外部命令闸门装上并自检通过。
# 所以每加一条都要过一遍它的调用链；闸门报出来的，要么打桩、要么登记到 PROBE_SKIP。
PROBES = {
    "main": ("/api/theme", "/api/ai/mcp_info", "/api/resources/mirror", "/api/skills/installed"),
    "worker": ("/health",),
    "inline": (),
}

# 路由清单快照与只读接口探活基线（tests/test_role_routes.py 的 R7 / R8 维护，显式更新）
INVENTORY = os.path.join(ROOT, "tests", "route_inventory.json")
PROBE_BASELINE = os.path.join(ROOT, "tests", "route_probe_baseline.json")

# 「仅 GET、无路径参数」的规则里**不探**的例外。登记的每一条都必须仍然是这样的规则——
# 接口删了 / 改成 POST 了，tests/test_role_routes.py 会报「登记过期」。
# 为什么不探（AGENTS.md：隔离管不到的路径，测试自己兜住）：测试隔离只管落盘与临时
# 目录；下面这些会联网、拉起用户本机的命令、或去敲用户真实运行中的本机端口。
PROBE_SKIP = {
    "main": {
        "/api/resources/net_check": "联网探测镜像源，最长等 25 秒",
        "/api/resources/latest": "读真实的 %APPDATA%\\npm，读不到就执行 npm root -g，再联网查 registry",
        "/api/resources/status": "res_boot.probe_claude 真跑 git --version 与用户全局 npm 目录下的 claude.exe --version",
        "/api/resources/prepare": "res_prepare.snapshot 逐项跑探测（git --version、claude --version、node --version 等"
                                 "外部命令），并读真实的 工具目录\\offline_runtime\\.setup_state.json",
        "/api/skills/registry": "访问 skills.sh，并起后台线程联网补描述",
        "/api/skills/status": "探测数据源可达性（联网）",
        "/api/claude/version": "真跑 claude --version",
        "/api/snip/img": "等截图临时文件最多 3 秒，纯耗时无信息量",
        "/api/stream": "SSE 总线（长连接）",
        "/api/ai/stream": "SSE（长连接）",
        "/api/update_server/status": "update_server._lan_ip 对 8.8.8.8:80 做一次 UDP connect（选源地址，"
                                     "不发包，但确实是指向外网的系统调用）；没有默认路由时还会解析主机名",
    },
    "worker": {
        "/api/proxy/status": "对本机固定端口判活——会 ping 到用户真实运行中的代理",
        "/api/proxy/events": "SSE（长连接）",
        "/api/harness/mcp_list": "真跑 claude mcp list（启动用户的 claude 与 MCP 服务器）",
        "/api/harness/v4/stream": "SSE（长连接）",
        "/api/lanzi/sso_probe": "匿名探测 SSO（联网）",
    },
}

# 显式更新探活基线的开关（tests/test_role_routes.py 的 R8）：只有它是 1 的那一轮才探
# **全部**推导出的只读接口（含基线里没有的新接口）
UPDATE_PROBES_ENV = "FC_UPDATE_ROUTE_PROBES"


def probe_list(role, every=None):
    """默认探活的只读接口。

    **先审后探**：只探基线 tests/route_probe_baseline.json 里已有的（= 上次登记时审过、
    记了预期状态码的），并上第 1 层手写的 PROBES。新出现的只读接口**不探**——外部命令
    闸门只拦「起新进程」，拦不住联网、写注册表、按 %APPDATA% 铺文件；一条带这些副作用
    的新 GET，不该在它被登记之前就在三个角色子进程里各执行一遍。新接口由 R8 报出来
    （「新出现的只读接口」），审过了再设 FC_UPDATE_ROUTE_PROBES=1 跑一轮（``every=True``）
    探它并把状态码写进基线。"""
    with open(INVENTORY, encoding="utf-8") as f:
        inv = json.load(f)
    gets = {rule for rule, methods, _h in inv.get(role) or []
            if list(methods) == ["GET"] and "<" not in rule}
    if every is None:
        every = os.environ.get(UPDATE_PROBES_ENV) == "1"
    if not every:
        with open(PROBE_BASELINE, encoding="utf-8") as f:
            gets &= set(json.load(f).get(role) or ())
    return sorted((gets - set(PROBE_SKIP.get(role, ()))) | set(PROBES[role]))

# 不许带进子进程的环境：形态开关、真应用实例的门、主进程注入的内部密钥与 worker
# 握手参数、别的测试留下的落点指定。留着，测出来的就不是「干净进程的真实启动」。
#
# FC_STATE_DIR 也在内：app_state 的测试隔离对「已设的 FC_STATE_DIR」尊重不改，子进程
# 一继承就和 pytest 父进程、和另外两个角色的子进程共用同一个数据目录——config、各种
# 缓存互相串（全量里父进程沙箱先有了版本缓存，子进程读到就不再去算版本串）。剥掉之后
# 子进程自己分到 fc_test_state_<自己的进程号>，退出时由 role_child 清；是不是真的
# 各用各的，由 check_self_report 拿它自报的 pid 钉住。
STRIP_ENV = ("CLAUDE_INLINE", "FC_APP_BOOT", "FC_INTERNAL_SECRET", "HARNESS_AGENTS_DIR",
             "HARNESS_TIER_SETTINGS", "CLAUDE_WORKER_PORT",
             "CLAUDE_WORKER_PARENT_PID", "CLAUDE_WORKER_MAIN_ORIGIN", "CLAUDE_WORKER",
             "FC_SKILLS_TARGET", "FC_ENDPOINT_FILE", "FC_STATE_DIR", "FC_ROLE_NO_W5",
             # 壳 spawn 后端时注入的实例身份（electron/main.js）：启动亲和令牌、壳的进程号
             # 与可执行、后端的可执行 / 命令、AI 浏览器的 CDP 口。**后端是读它们的**
             # （main.py 按 FC_BOOT_TOKEN 认壳启动、按 FC_SHELL_PID 找父进程；
             # perf_boost._apply_priority 按 FC_SHELL_PID 给壳的进程树提权；updater 与
             # file_assoc 读 FC_SHELL_EXE；devtools_cdp 读 FC_CDP_PORT）——测试子进程不是
             # 壳拉起来的实例，带着真实实例的身份就不是「干净启动」：一旦哪条路径读到它，
             # 动的是用户正在运行的壳
             "FC_CDP_PORT", "FC_SHELL_EXE", "FC_SHELL_APP", "FC_SHELL_PID",
             "FC_BACKEND_EXE", "FC_BACKEND_CMD", "FC_PYTHON", "FC_BOOT_TOKEN",
             # 会改变角色子进程形态 / 落点的其余变量（对照 src/ 里 os.environ 的读点挑出来的）：
             # SERIAL_LOG_DIR 把串口日志目录指到别处——那是个写盘点，父进程环境里残留着
             # 它，子进程的日志就可能落到沙箱外；HARNESS_DEBUG_WEB 让入口直读源码目录的
             # 前端资源；FC_NO_EXIT_AUDIT 关掉退出审计
             "SERIAL_LOG_DIR", "HARNESS_DEBUG_WEB", "FC_NO_EXIT_AUDIT")

SELF_REPORTED = ("state_dir", "tmpdir", "data_dir", "home_dir", "config_file", "user_home")

# 从无控制台的父进程（GUI 里的 AI 会话、pythonw）起子进程时，Windows 会给它开一个
# 控制台窗口——一闪一闪地弹在用户面前
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 写回沙箱副本的上限（秒）：刚写完的文件可能正被安全软件扫描（WinError 5 / 32）
REPLACE_WAIT = 8.0
# 还原失败、留在被改坏状态的沙箱副本文件。之后的用例再用到它跑的就是改坏的代码，
# 结论不作数——用到沙箱副本的用例开头都查它。
# **进程级的一份**：本文件被按路径加载成好几份模块对象（conftest 一份、每个 test_role_*
# 各一份）。每份各自一个集合的话，「毒」只认得出是哪一份记的——一个文件里的还原失败，
# 另一个文件从同一份副本起子进程就查不到。挂在 sys.modules 的一个规范名下，所有副本共用
_SHARED = sys.modules.get("_fc_role_runner_shared")
if _SHARED is None:
    _SHARED = sys.modules["_fc_role_runner_shared"] = types.ModuleType("_fc_role_runner_shared")
    _SHARED.POISONED = set()
POISONED = _SHARED.POISONED


class RoleChildError(AssertionError):
    """子进程没起好 / 自报不通过：用例直接失败，不出任何结论。"""


def _unchanged(path, original):
    """文件此刻的内容还是不是 original（没给、或读不回来，一律算不是）。"""
    if original is None:
        return False
    try:
        with open(path, "rb") as f:
            return f.read() == original
    except OSError:
        return False


def write_back(path, data, original=None, budget=REPLACE_WAIT):
    """把沙箱副本里的一个文件写成 data（变异用例的改写与还原）。带上界重试。

    到预算仍写不进去时分两种（AGENTS.md：「没出事」不等于「被挡住」，先排除最坏的）：
    - 文件内容还是 ``original``（改动之前的字节——改写那一步没落下去）：它没被改坏，
      原样抛 PermissionError，只有这一个用例失败，副本照常可用；
    - 读不回来、或已经不是 original：它留在了不知道什么的状态——记进 POISONED 并抛。
      裸写一次失败就放弃的话，那份变异就留在共享的副本里，后面用同一个副本的用例
      全在跑改坏的代码。**还原**那一次不传 original：写不回去就是坏状态，一定记。
    不是「被占着」的写失败（磁盘满、IO 错误）同理：open("wb") 成功的那一刻文件已经被
    截成空，写到一半失败它就是半截的。只有「open 就没成功」的那一种（路径不存在）
    文件确实没动，原样抛。"""
    import time

    path = str(path)
    err = None
    end = time.monotonic() + budget
    while True:
        try:
            with open(path, "wb") as f:
                f.write(data)
            return
        except FileNotFoundError:
            raise                 # open 就没成功：文件没被创建，也没被改
        except PermissionError as e:
            err = e
            if time.monotonic() >= end:
                break
            time.sleep(0.2)
        except OSError as e:
            err = e
            break
    if _unchanged(path, original):
        raise err                 # 文件没变：不污染副本
    POISONED.add(os.path.normcase(os.path.abspath(path)))
    raise RoleChildError("沙箱副本里的 %s 没能写成要写的样子，也没能还原（%s）——它留在被改坏的"
                         "状态，之后用到这个副本的用例不出结论" % (path, err))


def assert_not_poisoned(*paths):
    """用到沙箱副本之前先查：这份副本里没有还原失败的文件 / 没挪回来的目录。给目录时，
    留在坏状态的东西只要落在它之下就算。run(src_root=…) 对每个从副本起子进程的调用
    都先过这一道——不用每个变异用例自己记得查。"""
    hit = []
    for p in paths:
        full = os.path.normcase(os.path.abspath(str(p)))
        hit += [x for x in POISONED if x == full or x.startswith(full + os.sep)]
    if hit:
        # 路径逐个打印、不打印列表（repr 会把反斜杠转义成 \\，照着报文去搜路径搜不到）
        raise RoleChildError("沙箱副本里有还原失败、留在被改坏状态的文件，结论不作数：\n  %s\n"
                             "（它属于本次 pytest 进程里的某一次还原失败——那个用例已经报过；"
                             "这份副本不能再用）" % "\n  ".join(sorted(hit)))


def load(path, name):
    """按路径加载一个文件、取它的东西（不依赖 pytest 的 import 模式）。"""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# 「在沙箱内」的比对直接复用 test_backend_import_all.py 的 _inside——它已经带着
# 「同前缀的兄弟目录必须判在外」的反向自检，别再写一个。
_inside = load(IMPORT_ALL_TEST, "_import_all_test")._inside
# 在插件 setup 里注册、不在声明里的蓝图：登记在 role_child.py，与
# test_backend_import_all.py 的清单推导共用一份，不各写各的。
_CHILD_MOD = load(CHILD, "_role_child")
SETUP_REGISTERED = _CHILD_MOD.SETUP_REGISTERED


def check_self_report(res, root=TEMP_ROOT):
    """子进程自报的隔离：认出测试身份，每个落盘位置都在沙箱内、不在 C 盘，数据目录
    是它**自己**的沙箱（fc_test_state_<它的进程号>）——沿用了别的进程的数据目录就不算；
    家目录是启动器指给它的那一个（child_env 把 USERPROFILE / HOME 指进沙箱）。子进程
    看到的「~」要是沙箱里别的目录，经 expanduser 找用户目录的代码（技能目录、
    settings.json）就落到了别处——两个进程共用一个家，和共用一个数据目录是同一种不隔离。
    「在沙箱内、不在 C 盘」两条放得过它：它确实在沙箱里，只是不是那一个。"""
    bad = []
    if res.get("isolated") is not True:
        bad.append("子进程没有认出测试身份（isolated=%r）" % (res.get("isolated"),))
    for k in SELF_REPORTED:
        v = res.get(k)
        if not v:
            bad.append("子进程没有自报 %s（%r）" % (k, v))
        elif not _inside(root, v):
            bad.append("%s 不在沙箱 %s 内：%r" % (k, root, v))
        elif os.path.normcase(v).startswith("c:"):
            bad.append("%s 落在 C 盘：%r" % (k, v))
    if res.get("state_dir"):
        own = "fc_test_state_%s" % res.get("pid")
        if os.path.basename(os.path.normpath(res["state_dir"])) != own:
            bad.append("state_dir 不是本进程自己的沙箱 %s：%r——它与别的进程共用数据目录，"
                       "读到的 config / 缓存不是「干净启动」的" % (own, res["state_dir"]))
    # 期望值 _home 由 run() 填（启动器指给这个子进程的那一个）；直接拿构造的报告来比的
    # 用例没有它，无从比起
    home = res.get("_home")
    if home and res.get("user_home"):
        # 两边同样解析后再比（同 _inside）：联结点、8.3 短名、大小写不算不同
        seen = os.path.normcase(os.path.realpath(os.path.abspath(res["user_home"])))
        want = os.path.normcase(os.path.realpath(os.path.abspath(home)))
        if seen != want:
            bad.append("user_home 不是启动器指给它的家目录：%r（应为 %r）——子进程看到的「~」"
                       "跑到了别处" % (res["user_home"], home))
    return bad


def child_env(home, role, src_root, w5=True):
    env = dict(os.environ)
    for k in STRIP_ENV:
        env.pop(k, None)
    if role == "inline":
        env["CLAUDE_INLINE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if not w5:
        env["FC_ROLE_NO_W5"] = "1"      # 这一轮不验 W5（见 role_child.run）
    # expanduser 不受测试隔离管（/api/skills/installed 读 ~/.claude/skills、技能同步的
    # 落点都按它找）：把家目录指进沙箱
    env["USERPROFILE"] = str(home)
    env["HOME"] = str(home)
    if src_root:
        env["FC_ROLE_ROOT"] = str(src_root)
    else:
        env.pop("FC_ROLE_ROOT", None)
    return env


def run(role, workdir, src_root=None, tag="", probes=None, behavior=None, w5=True):
    """起一个角色的子进程，返回它报上来的事实（附退出码与 stderr 尾部）。

    ``src_root`` 给了就从那个沙箱副本导入（变异用例）；``probes`` 给了就探那几条
    （默认是 probe_list(role)：推导出的只读接口全集；变异用例传 () 省时间）；
    ``behavior`` 给了就另走一遍行为阶段（第 3 层：查表 + 触发，清单由
    tests/test_role_behavior.py 算出），不给就没有 ``behavior`` 字段；
    ``w5=False`` 这一轮不验 W5（第 4 层移走一个域：验的是「其余照常起」，不是 W5）。"""
    workdir = pathlib.Path(workdir)
    if src_root:
        # 这份副本里若有还原失败的东西，子进程跑的就是改坏的代码——不出结论
        assert_not_poisoned(src_root)
    probes = list(probe_list(role) if probes is None else probes)
    out = workdir / ("result-%s%s.json" % (role, tag))
    pf = workdir / ("probes-%s%s.json" % (role, tag))
    pf.write_text(json.dumps(probes), encoding="utf-8")
    argv = [sys.executable, CHILD, role, str(out), str(pf)]
    if behavior is not None:
        bf = workdir / ("behavior-%s%s.json" % (role, tag))
        bf.write_text(json.dumps(behavior, ensure_ascii=False), encoding="utf-8")
        argv.append(str(bf))
    home = workdir / ("home-%s%s" % (role, tag))
    home.mkdir(exist_ok=True)
    try:
        cp = subprocess.run(
            argv, cwd=ROOT,
            env=child_env(home, role, src_root, w5=w5),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=CHILD_TIMEOUT, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as e:
        raise RoleChildError("%s 子进程 %s 秒没有退出（%s）\n--- stderr 尾部 ---\n%s"
                             % (role, CHILD_TIMEOUT, src_root or ROOT, (e.stderr or b"")[-2500:]))
    if not out.is_file():
        raise RoleChildError(
            "%s 子进程没有写出结果（exit=%s，%s）\n--- stdout ---\n%s\n--- stderr ---\n%s"
            % (role, cp.returncode, src_root or ROOT, cp.stdout[-1500:], cp.stderr[-3000:]))
    res = json.loads(out.read_text(encoding="utf-8"))
    res["_returncode"] = cp.returncode
    res["_stderr_tail"] = cp.stderr[-3000:]
    res["_home"] = str(home)
    res["_root"] = os.path.realpath(src_root or ROOT)
    return res


def gate(res):
    """自报不齐、落在沙箱外、崩溃、退出码非 0——直接失败，不出任何结论。"""
    role = res.get("role", "?")
    bad = check_self_report(res)
    if bad:
        raise RoleChildError("%s 子进程的隔离自报不通过，整组用例不出结论：%s\n--- stderr 尾部 ---\n%s"
                             % (role, "；".join(bad), res["_stderr_tail"]))
    if res.get("aborted") or res.get("crashed") or res["_returncode"] != 0:
        raise RoleChildError(
            "%s 子进程没有正常走完（exit=%s，aborted=%r，crashed=%r，从 %s 导入）"
            "\n--- stderr 尾部 ---\n%s"
            % (role, res["_returncode"], res.get("aborted"), res.get("crashed"),
               res["_root"], res["_stderr_tail"]))
    if res.get("after_entry_error"):
        # 入口走完了、后面的步骤（探活 / W5 / 行为触发）却抛了：入口是否成立与它无关，
        # 但依赖「后面也走完了」的结论（W5、行为链、探活）一律不出
        raise RoleChildError(
            "%s 子进程在入口之后的「%s」一步抛了：%s: %s（从 %s 导入）"
            % (role, res["after_entry_error"][0], res["after_entry_error"][1],
               res["after_entry_error"][2], res["_root"]))
    # 「从哪导入」是子进程自己报的，不信启动参数
    assert os.path.normcase(res["root"]) == os.path.normcase(res["_root"]), res["root"]
    assert _inside(res["_root"], res["src_file"]), (res["_root"], res["src_file"])
    # 外部命令闸门：子进程必须自报，且清单必须为空（见 role_child.py 文件头）。
    # 这一条放在这里而不是某个用例里：任何用到子进程报告的结论，都以「它没跑过用户
    # 机器上的命令」为前提。前提的前提是闸门本身有效——所以先看它自己的自检
    # （装好后与行为阶段之后各一次：拿明知该拦的假命令试每个入口）。「清单为空」
    # 只有在自检通过时才是结论。
    st = res.get("gate_selftest")
    if not isinstance(st, dict) or set(st) != {"before", "after"}:
        raise RoleChildError("%s 子进程没有自报 gate_selftest（外部命令闸门的自检没有跑完）：%r"
                             % (role, st))
    if st["before"] or st["after"]:
        raise RoleChildError(
            "%s 子进程的外部命令闸门自检不通过——它的 blocked 清单不可信，整组用例不出结论：\n  %s"
            % (role, "\n  ".join("装好后：%s" % x for x in st["before"])
               + "\n  ".join("行为阶段之后：%s" % x for x in st["after"])))
    blocked = res.get("blocked")
    if blocked is None:
        raise RoleChildError("%s 子进程没有自报 blocked（外部命令闸门没有装上？）" % role)
    if blocked:
        raise RoleChildError(
            "%s 子进程想拉起外部命令（已被闸门拦下、没有真跑）：\n  %s\n"
            "——入口 / 探活 / 行为触发里有会执行用户本机命令的路径，按 AGENTS.md 打桩或登记"
            % (role, "\n  ".join("%s %s\n      现场：%s" % tuple(x) for x in blocked)))
    # 网络闸门同理（role_child._install_gates）：test client 本来就不需要网络；想联网的
    # 接口按 AGENTS.md 登记为不探。自检不通过时「清单为空」同样不算结论（上面已经红过）
    net = res.get("net_blocked")
    if net is None:
        raise RoleChildError("%s 子进程没有自报 net_blocked（网络闸门没有装上？）" % role)
    if net:
        raise RoleChildError(
            "%s 子进程想联网（已被闸门拦下、没有真连）：\n  %s\n"
            "——入口 / 探活 / 行为触发里有会联网的路径，按 AGENTS.md 打桩或登记为不探"
            % (role, "\n  ".join("%s %s\n      现场：%s" % tuple(x) for x in net)))
    # 工具目录闸门同理（role_child._install_tool_dir_gate）：子进程不许往沙箱之外的工具
    # 目录补放文件。它包的是 res_boot 上的函数、res 域不在时装不上（第 4 层移走一个域的
    # 用例）——域挂上了（能力表里有 res/ 开头的模块）闸门却没装上，说明那一步坏了
    td = res.get("tool_dir_blocked")
    if td is None:
        raise RoleChildError("%s 子进程没有自报 tool_dir_blocked（工具目录闸门没有装上？）" % role)
    if not res.get("tool_dir_gate") and any(c.startswith("res/") for c in res.get("caps") or []):
        raise RoleChildError("%s 子进程的 res 域挂上了，工具目录闸门却没有装上——它的清单为空不算结论" % role)
    if td:
        raise RoleChildError(
            "%s 子进程想往沙箱之外的工具目录补放文件（已被闸门拦下、没有真写）：\n  %s\n"
            "——入口 / 探活 / 行为触发里有会走到补放运行库的路径，触发器先把落点指到沙箱里"
            % (role, "\n  ".join("%s %s\n      现场：%s" % tuple(x) for x in td)))


def check_external_registry(results):
    """KNOWN_EXTERNAL 不许过期，返回问题列表：整轮三个角色里都没被尝试过的键，是登记时
    的情况已经不在了（这份清单里的命令在入口期无条件发生，与机器环境无关）。

    NO_EXEC 不做这项检查：node 探测只在「内置 bili 运行时没装」时才走得到——装了就
    直接返回内置路径、根本不查 node。有没有人查询取决于机器环境，装了资源包的机器上
    整轮没人查是正常的，不是登记过期。屏蔽本身是否有效由子进程的闸门自检证明
    （role_child._gate_selftest）。"""
    rc = _CHILD_MOD
    denied = set()
    for res in results.values():
        denied |= set(res.get("denied_known") or ())
    stale = [k for k in rc.KNOWN_EXTERNAL if k not in denied]
    return ["外部命令登记过期（整轮没人尝试，从 role_child.py 的 KNOWN_EXTERNAL 里删掉）：%r" % k
            for k in stale]


def make_workdir():
    """本模块的落盘根：沙箱内（工程 .temp，或 FC_TEST_TMP 指定的根）、与 pytest 的
    tmp_<进程号> **平级**的一个目录；用完由调用方 remove_workdir。

    刻意不用 pytest 的 tmp_path：它在 tmp_<进程号> 之下，而 TMPDIR 正指向那里。沙箱
    变异用例要把 src/ 拷进这个目录、让子进程从副本导入——副本里的 app_state 把
    「此刻的 tempfile.gettempdir()」当成系统临时目录去比对（它假设那时尚未被改），
    而子进程继承了本进程的 TMPDIR，于是副本工程自己的 .temp 落在 tmp_<进程号>
    之下，被误判成「测试落盘目录在系统临时目录里」而拒绝启动。放在平级位置就不在
    其下（app_state.py::_fc_test_scratch_root 的这个误判本身没有修）。"""
    import tempfile

    import src.app_state as st

    # 落盘根自己先过硬条件（realpath：根若是指向 C 盘的联结点，字符串比对看不出来）
    root = os.path.realpath(TEMP_ROOT)
    drive = os.path.splitdrive(root)[0].lower()
    assert drive and drive != "c:", "测试落盘根在 C 盘（用户令：不允许在 C 盘跑任何测试）：%s" % root
    assert os.path.normcase(root) != os.path.normcase(os.path.realpath(ROOT)) and root != drive + os.sep, (
        "测试落盘根不该是盘根或工程根本身：%s" % root)

    d = os.path.join(TEMP_ROOT, "role_smoke-%d" % os.getpid())
    assert _inside(TEMP_ROOT, d), "落盘根不在沙箱内：测试隔离没有生效（%s）" % d
    assert not _inside(tempfile.gettempdir(), d), (d, tempfile.gettempdir())   # 见上
    assert st.FC_TEST_ISOLATED, "本进程不是测试身份：测试隔离没有生效"
    os.makedirs(d, exist_ok=True)
    return pathlib.Path(d)


def remove_workdir(d):
    """子进程都已退出；只删自己这一个。"""
    import src.app_state as st

    st._fc_test_rmtree(str(d))


def run_all(workdir, behavior=None):
    """三个角色各起一次子进程，每个都先过自报核对；返回 {角色: 事实}。

    ``behavior`` 是 {角色: 行为清单}（第 3 层；None 或某角色缺失 = 该角色不走行为阶段）。"""
    out = {}
    for role in ROLES:
        res = run(role, workdir, behavior=(behavior or {}).get(role))
        gate(res)
        out[role] = res
    return out


_BEHAVIOR_MOD = None


def behavior():
    """tests/helpers/role_behavior.py 的那一份（整次只加载一次：调用图建一次要几秒）。"""
    global _BEHAVIOR_MOD
    if _BEHAVIOR_MOD is None:
        _BEHAVIOR_MOD = load(BEHAVIOR, "_role_behavior_plan")
    return _BEHAVIOR_MOD


def behavior_plan():
    """第 3 层的行为清单 {角色: {"b1": 查表清单, "b2": 触发清单}}（只产清单，复用
    test_capability 的扫描器）。"""
    return behavior().plan_all()
