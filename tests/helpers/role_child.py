# -*- coding: utf-8 -*-
"""子进程：以**真实入口**起一个进程角色，把该角色的事实写成 JSON。

用法：``python tests/helpers/role_child.py <main|worker|inline> <结果文件> [探活清单.json]
[行为清单.json]``

由 tests/test_role_smoke.py 起动并核对（设计：docs/设计历史/设计_角色化测试_2026-12-04.md）。
为什么要在子进程里做：pytest 进程与真实进程有三点不同——挂载形态（conftest 设了
``CLAUDE_INLINE=1``，挂的是全集）、能力表（conftest 的夹具不分进程登记全部插件）、
启动入口（worker 的入口没有任何单测走过）。在 pytest 进程里清表重装来冒充角色，
验不到真实入口挂出来的结果。

- main   ：``import src.server``（导入期 ``_plugins_mount(app, process="main")``）
- worker ：``import src.worker_app`` → ``build_app()``
- inline ：``import src.server``（``CLAUDE_INLINE=1``，全集）

环境由父进程备好（``CLAUDE_INLINE`` 只在 inline 角色里设；``FC_APP_BOOT`` /
``FC_INTERNAL_SECRET`` / ``CLAUDE_WORKER*`` 一律不在）。argv[0] 在 tests/ 下即测试
身份 → 锚点 / 数据目录 / 临时文件全部隔离到工程 .temp\\；本文件开头再设一遍血缘
标记，自报的路径写进结果，由父测试核对——隔离是否生效不看启动器怎么说。

变异用例让本文件从沙箱副本导入（环境变量 ``FC_ROLE_ROOT=<沙箱根>``）：被导入的
app_state 在沙箱里，它的工程根、沙箱、临时目录就都落在沙箱内（``APP_DIR`` 按
``__file__`` 上溯，不读环境变量）。

**本子进程不拉起任何外部命令**（AGENTS.md：会拉起用户本机命令的路径测试自己兜住）。
测试隔离只管落盘与临时目录，管不到「入口导入期顺手跑一个 ``node --version``」——
worker 导入 ``src.net.proxy`` 时模块顶层的 ``_detect_bili_cmd()``，在内置 bili 运行时
没装的机器上（开发机、没有资源包的隔离副本）就会这么做，而探活计时只量接口、看不到
它。两道：

1. ``shutil.which`` 对 NO_EXEC 里的名字答「找不到」：这些探测链找不到可执行文件就不
   执行任何命令，比「让它去跑、再拦下报错」干净。装了内置运行时的机器上这条路径根本
   走不到，所以 NO_EXEC 不做「整轮必须被查询过」的过期检查（那是机器环境，不是登记
   过期）；屏蔽是否有效由下面的自检证明。
2. 硬闸门：``subprocess.Popen`` / ``os.system`` / ``os.popen`` / ``os.spawn*`` /
   ``os.exec*`` / ``os.startfile`` 一律记下并抛 PermissionError。被拦的清单写进报告，
   父进程要求它为空（``role_runner.gate``）——入口 / 探活 / 行为触发再冒出别的外部
   命令，结果是守卫红，而不是测试悄悄跑了用户机器上的东西。

**闸门覆盖不到的起进程通道**（登记，不是漏）：它接管的只是 Python 标准库的入口。第三方
扩展在自己的 C 代码里直接调 Win32 的不经过它们，闸门既拦不下也不记——对这几条，
「blocked 为空」不是结论。已知的一处：pywinpty 的 ``PtyProcess.spawn``
（``src/term/shell_conn.py`` 的 ConPTY；起进程在 ``_winpty`` 扩展里，Python 层只拿
``subprocess.list2cmdline`` 拼命令行）；凡是经 ``ctypes`` 直调 ``CreateProcess*`` /
``ShellExecute*`` 的代码同理。当前探活清单（``role_runner.PROBES`` 与基线）与行为登记表
（``role_behavior.REG``）都不触及它们。要加会走到 term 域 PTY 的触发器之前，先在
``_install_gates`` 里补上、并在 ``_gate_selftest`` 里同步试一遍，要么打桩。

KNOWN_EXTERNAL 里每个键整轮都必须真的被尝试过（``denied_known``，父进程比对）——那份
清单里的命令在入口期无条件发生，与环境无关，没人尝试就是登记过期。

**闸门自检**（``_gate_selftest``）：装好之后与行为阶段之后各一次，拿明知该拦的假命令
把每个入口试一遍。第一版闸门有一处写错，命令全被拒却一条没记，每个子进程都自报
blocked=[]、全部用例绿——以空结果为通过的检查，必须拿已知该报的坏样本证明它会报。

**这个子进程也不联网**（``NET_BLOCKED``，``role_runner.gate`` 同样要求它为空）：test
client 本来就不需要网络；探活清单里一条会联网的接口（UDP connect、解析主机名、HTTP
请求）在没被登记之前就该被拦下报出来，而不是悄悄跑过。拦的是 connect / connect_ex /
sendto / create_connection / getaddrinfo / gethostbyname——构造 socket 不拦。
``_lan_ip`` 那种「UDP connect 选源地址」也走 connect，一样拦（它自己兜底回 127.0.0.1）。
``_winapi.CreateProcess``（``multiprocessing`` 的 spawn 走它）也拦。

**这个子进程也不往沙箱之外的工具目录写**（``TOOL_DIR_BLOCKED``，``role_runner.gate`` 同样要求它
为空）：res_boot.applocal_crt 会往工具目录 offline_runtime\\<项>\\ 里补放安装包自带的运行库，
安装落位、探测前、给 AI 会话拼环境前三处都会调它。子进程默认从**真实工程**导入（只靠环境
变量隔离数据目录），它眼里的工具目录就是用户真实的那个——行为触发里走到拼环境的那一条
（t_session_doc_chain）2026-12-07 起就会写进去。两道：触发器自己把落点指到沙箱里；这里是
兜底，入口导入**之后**才装得上（要包的是模块上的函数），自检并入 _gate_selftest。

行为阶段（第 3 层，可选的第 4 个参数：行为清单.json）：入口走完后按清单查表、触发
跨进程依赖点所在的函数——触发器在 tests/helpers/role_triggers.py。放在探活**之后**：
上传一个附件、往令牌表里写东西，不该影响「只读接口探活」那一条基线。

结尾必须是 ``os._exit``：``src.server`` 与各域模块会留下非 daemon 线程，正常返回
会挂住测试。退出前清掉自己那个沙箱（atexit 不执行）。

与 import_all_child.py 的关系：职责不同（那个是真实导入全部模块），骨架相同；
共用的两个函数从它那里按路径加载，不复制。那个子进程的 ``__main__`` 也装这里的闸门
（按路径取 ``_install_gates`` / ``_gate_selftest``）——所以**本文件的模块顶层不能有
副作用**：父进程会按路径加载它取常量，改 sys.path / 环境变量的那几句放进 ``_bootstrap``。
"""
import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

try:
    import _winapi                      # Windows 专属；multiprocessing 的 spawn 走它
except ImportError:                     # pragma: no cover
    _winapi = None

# ---- 外部命令闸门（见文件头的说明）----
# 只在 ``__main__`` 里装（_install_gates）：父进程会按路径加载本文件取常量
# （role_runner.SETUP_REGISTERED / NO_EXEC），装在模块体上等于把闸门装到 pytest 自己
# 身上——整个测试套件里凡是要起子进程的用例都会被拦。
# 只留 node：npm / npx 的探测都在 which("node") 找到之后才会发生，node 答找不到就没有
# 人去问它们。不做过期检查——见文件头第 1 条
NO_EXEC = ("node",)                 # which 对这些名字答「找不到」
# 入口 / 探活 / 行为触发里**已知会尝试**的外部命令（规范化为「可执行文件 子命令」）。
# 闸门照样拒绝、不真跑——被测代码自己兜住（版本串取兜底值）；登记只为两件事：
# 它不进 blocked（否则每次都红），以及整轮里每个键都必须真的被尝试过（登记过期即红）。
# 新冒出来的命令不在这里 → blocked 非空 → role_runner.gate 红。
KNOWN_EXTERNAL = {
    "git log": "harness/version.py 算前端 ?v= 版本串：沙箱里没有版本缓存就同步跑（只读）；"
               "它被拒后走不到 git rev-parse，所以那个不登记",
}
BLOCKED = []                       # 想拉起、且没有登记的外部命令 [[来源, 命令, 现场]]
NET_BLOCKED = []                   # 想建立的连接 / 想做的解析 [[入口, 地址, 现场]]
TOOL_DIR_BLOCKED = []              # 想往沙箱之外的工具目录补放文件 [[项, 目标目录, 现场]]
_TOOL_GATE = {"on": False}         # 工具目录闸门装上了没有（res 域不在时装不上，如实自报）
DENIED_KNOWN = set()               # 被拒绝的已登记命令 {键}
WHICH_ASKED = set()                # NO_EXEC 里被查询过的名字
SELFTEST = {"before": None, "after": None}   # 闸门自检结果 {时机: 问题列表}，见 _gate_selftest
NOW = {"phase": "入口", "probe": None}       # 闸门拦到东西时正在做什么：定位「谁想跑外部命令」


def _where():
    """调用现场：阶段、正在探活的接口、最近的几个本工程源码帧。报错时直接指到代码行。"""
    import traceback
    frames = [f for f in traceback.extract_stack() if (f.filename or "").replace("\\", "/").find("/src/") >= 0]
    tail = " ← ".join("%s:%d %s" % (os.path.basename(f.filename), f.lineno, f.name) for f in frames[-3:])
    return "%s%s｜%s" % (NOW["phase"], "（探活 %s）" % NOW["probe"] if NOW.get("probe") else "", tail)


def _cmd_key(args):
    parts = args.split() if isinstance(args, str) else [str(x) for x in (args or ())]
    if not parts:
        return ""
    exe = os.path.splitext(os.path.basename(parts[0]))[0].lower()
    return exe + (" " + parts[1] if len(parts) > 1 else "")


def _cmd_text(cmd):
    """闸门收到的「命令」参数长什么样都有：字符串、参数列表、字节串、os.spawn* 的 mode
    整数……统一成一行文本。闸门自己不许因为参数类型不对先抛别的异常——那会把
    PermissionError 换成 TypeError，被测代码里 ``except OSError`` 的兜底就接不住了。"""
    if isinstance(cmd, bytes):
        return cmd.decode("utf-8", "replace")
    if isinstance(cmd, str):
        return cmd
    if isinstance(cmd, (list, tuple)):
        return " ".join(str(x) for x in cmd)
    return repr(cmd)


def _deny(kind, cmd):
    text = _cmd_text(cmd)
    key = _cmd_key(text)
    if key in KNOWN_EXTERNAL:
        DENIED_KNOWN.add(key)
    else:
        BLOCKED.append([kind, text[:160], _where()])
    raise PermissionError("role_child：测试子进程不拉起外部命令（%s %s）" % (kind, text[:80]))


def _deny_net(kind, addr):
    addr = addr if isinstance(addr, str) else repr(addr)[:120]
    NET_BLOCKED.append([kind, addr, _where()])
    raise PermissionError("role_child：测试子进程不联网（%s %s）" % (kind, addr[:80]))


def _sandbox_root():
    """测试子进程允许落盘的根（与 role_runner.TEMP_ROOT 同一口径）：环境变量 FC_TEST_TMP
    指哪是哪，没设就是被导入的工程里的 .temp。"""
    v = (os.environ.get("FC_TEST_TMP") or "").strip()
    return os.path.normcase(os.path.realpath(os.path.abspath(v or os.path.join(ROOT, ".temp"))))


def _outside_sandbox(p):
    real = os.path.normcase(os.path.realpath(os.path.abspath(p)))
    root = _sandbox_root()
    return not (real == root or real.startswith(root.rstrip(os.sep) + os.sep))


def _install_tool_dir_gate():
    """接管「往工具目录补放运行库」这一个入口（res_boot.applocal_crt）：目标目录不在沙箱
    之内的记下并拒绝。必须在业务模块导入**之后**调（要包的是模块上的函数）。res 域不在
    （第 4 层移走一个域的用例）时没有可包的，如实记成没装上。"""
    try:
        rb = importlib.import_module("src.res.res_boot")
    except ImportError:
        return
    real = rb.applocal_crt
    if getattr(real, "_role_gate", False):
        return

    def guarded(kind, root, say=None):
        if _outside_sandbox(root):
            TOOL_DIR_BLOCKED.append([str(kind), str(root)[:160], _where()])
            raise PermissionError("role_child：测试子进程不往沙箱之外的工具目录补放文件（%s %s）"
                                  % (kind, root))
        return real(kind, root, say)
    guarded._role_gate = True
    rb.applocal_crt = guarded
    _TOOL_GATE["on"] = True


def _tool_dir_selftest(bad):
    """工具目录闸门的自检，问题并进 bad。假目标都是**不存在**的目录：闸门不在位时真的
    applocal_crt 也只是看一眼就返回（程序目录不在什么都不做），不会写任何东西。"""
    if not _TOOL_GATE["on"]:
        return
    gate = sys.modules["src.res.res_boot"].applocal_crt
    name = "fc-gate-selftest-%d" % os.getpid()
    outside = os.path.join(ROOT, "offline_runtime", name)       # 工程根下 = 沙箱之外
    n0 = len(TOOL_DIR_BLOCKED)
    try:
        gate("libreoffice", outside)
    except PermissionError:
        if len(TOOL_DIR_BLOCKED) != n0 + 1:
            bad.append("工具目录闸门把沙箱外的目标拒了，但没有记进清单")
    except BaseException as e:
        bad.append("工具目录闸门抛的是 %s（%s），不是 PermissionError" % (type(e).__name__, e))
    else:
        bad.append("工具目录闸门不在位：沙箱外的目标 %s 被放行了" % outside)
    finally:
        del TOOL_DIR_BLOCKED[n0:]
    if os.path.exists(outside):
        bad.append("工具目录闸门自检往沙箱之外写了东西：%s" % outside)
    inside = os.path.join(_sandbox_root(), name)
    n0 = len(TOOL_DIR_BLOCKED)
    try:
        got = gate("libreoffice", inside)
    except BaseException as e:
        bad.append("工具目录闸门把沙箱内的目标也拒了：%s: %s" % (type(e).__name__, e))
    else:
        if got != [] or len(TOOL_DIR_BLOCKED) != n0:
            bad.append("沙箱内的目标放行之后结果不对：%r（清单多了 %d 条）" % (got, len(TOOL_DIR_BLOCKED) - n0))


def _gated_os_names():
    """被接管的 os 级入口：名字以 spawn / exec 开头、且确实可调用的。**接管（_install_gates）
    与自检（_gate_selftest）用同一条规则**——各写一遍的话，接管了而自检没试的那几个等于
    不设防（2026-12-04 对抗审计：自检手写清单只试了 os.spawnv，exec 一族、sendto、
    gethostbyname_ex / gethostbyaddr 都没试）。"""
    return tuple(n for n in dir(os) if n.startswith(("spawn", "exec")) and callable(getattr(os, n, None)))


def _install_gates():
    """接管外部命令入口与网络入口。必须在任何业务模块导入之前调。"""
    import socket

    orig_which = shutil.which

    def which(cmd, *a, **k):
        base = os.path.splitext(os.path.basename(str(cmd)))[0].lower()
        if base in NO_EXEC:
            WHICH_ASKED.add(base)
            return None
        return orig_which(cmd, *a, **k)

    shutil.which = which

    def popen_init(self, args, *a, **k):
        _deny("Popen", args)

    subprocess.Popen.__init__ = popen_init
    for n in ("system", "popen", "startfile") + _gated_os_names():
        if callable(getattr(os, n, None)):
            # os.spawn*(mode, path, ...)：命令是第 2 个参数（第 1 个是 mode 整数）；其余入口在第 1 个
            def deny_os(kind=n, index=1 if n.startswith("spawn") else 0):
                def denied(*a, **k):
                    _deny("os." + kind, a[index] if len(a) > index else (a[0] if a else ""))
                return denied
            setattr(os, n, deny_os())
    if _winapi is not None and callable(getattr(_winapi, "CreateProcess", None)):
        def create_process(*a, **k):
            _deny("_winapi.CreateProcess", a[1] if len(a) > 1 else (k.get("cmd_line") or ""))
        _winapi.CreateProcess = create_process       # multiprocessing 的 spawn 走它
    # 网络：socket 是 Python 类（C 基类 _socket.socket 的子类），方法盖得掉。记名统一带
    # socket. 前缀（方法级与模块级入口同一个写法，报文里一眼认得出是哪一层的入口）
    for name in ("connect", "connect_ex", "sendto"):
        setattr(socket.socket, name,
                (lambda kind: lambda self, *a, **k: _deny_net("socket." + kind, a[0] if a else None))(name))
    for name in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr"):
        if callable(getattr(socket, name, None)):
            setattr(socket, name,
                    (lambda kind: lambda *a, **k: _deny_net("socket." + kind, a[0] if a else None))(name))


# 自检用的命令名是编的（哪个盘上都没有这个可执行文件）：闸门万一不在位，Popen 报的是
# 「找不到文件」，不会真执行任何东西。网络那几条同理：闸门不在位时连的是本机回环
# 地址上一个没人听的端口，被拒即止
_SELFTEST_CMD = "fc-gate-selftest"
_MIN_GATED_OS = 8          # spawn 一族在各平台都有 8 个：少于这个数说明「按规则找入口」本身坏了


def _gate_selftest():
    """闸门自己先证明自己有效，返回问题列表（空 = 有效）。

    「blocked 为空」只有在闸门确实会拦时才是结论。第一版闸门里有一处写错的
    os.path.splitext（返回元组）：命令全被拒了，却因为异常类型不对一条都没记——
    每个子进程都自报 blocked=[]，全部用例绿。以空结果为通过的检查，必须拿一个已知
    该报的坏样本证明它会报。所以**每一个**接管的入口都用明知该拦的假命令 / 假解析试
    一次：被拒、抛的是 PermissionError、未登记的记进对应的清单、NO_EXEC 里的答 None。
    试出来的记录随即移除。
    os 级的入口按 _gated_os_names() 逐个生成（与接管同一条规则），不手写清单：手写的
    漏一个，那一个就不设防。"""
    import socket

    bad = []
    asked0 = set(WHICH_ASKED)
    loopback = ("127.0.0.1", 9)           # discard 端口：没人听，闸门不在位时连接被拒即止
    nowait = getattr(os, "P_NOWAIT", 1)

    def sock(name, *a):
        s = socket.socket()
        try:
            return getattr(s, name)(*a)
        finally:
            s.close()

    cases = [
        ("Popen", lambda: subprocess.run([_SELFTEST_CMD, "--x"], capture_output=True), BLOCKED),
        ("os.system", lambda: os.system(_SELFTEST_CMD), BLOCKED),
        ("os.popen", lambda: os.popen(_SELFTEST_CMD), BLOCKED),
        ("os.startfile", lambda: os.startfile(_SELFTEST_CMD), BLOCKED),
    ]
    gated = _gated_os_names()
    if len(gated) < _MIN_GATED_OS:
        bad.append("os 的 spawn / exec 入口只找到 %d 个（应不少于 %d）——按规则找入口的那一步坏了"
                   % (len(gated), _MIN_GATED_OS))
    for n in gated:
        # spawn 族：(mode, path, args, env)；exec 族：(path, args, env)——闸门收任意参数，
        # 多给的无妨；闸门不在位时多给的 list / dict 让真实入口自己抛 TypeError，也红
        call = ((lambda f: lambda: f(nowait, _SELFTEST_CMD, [_SELFTEST_CMD], {}))(getattr(os, n))
                if n.startswith("spawn") else
                (lambda f: lambda: f(_SELFTEST_CMD, [_SELFTEST_CMD], {}))(getattr(os, n)))
        cases.append(("os." + n, call, BLOCKED))
    cases += [
        ("socket.connect", lambda: sock("connect", loopback), NET_BLOCKED),
        ("socket.connect_ex", lambda: sock("connect_ex", loopback), NET_BLOCKED),
        ("socket.sendto", lambda: sock("sendto", b"", loopback), NET_BLOCKED),
        ("socket.create_connection", lambda: socket.create_connection(loopback, timeout=0.2), NET_BLOCKED),
        ("socket.getaddrinfo", lambda: socket.getaddrinfo("localhost", 80), NET_BLOCKED),
        ("socket.gethostbyname", lambda: socket.gethostbyname("localhost"), NET_BLOCKED),
        ("socket.gethostbyname_ex", lambda: socket.gethostbyname_ex("localhost"), NET_BLOCKED),
        ("socket.gethostbyaddr", lambda: socket.gethostbyaddr("127.0.0.1"), NET_BLOCKED),
    ]
    if _winapi is not None and callable(getattr(_winapi, "CreateProcess", None)):
        cases.append(("_winapi.CreateProcess",
                      lambda: _winapi.CreateProcess(None, _SELFTEST_CMD, None, None, False, 0,
                                                    None, None, None),
                      BLOCKED))
    for kind, call, sink in cases:
        n0 = len(sink)
        try:
            call()
        except PermissionError:
            if len(sink) != n0 + 1:
                bad.append("%s 被拒了，但没有记进清单" % kind)
        except BaseException as e:
            bad.append("%s 闸门抛的是 %s（%s），不是 PermissionError" % (kind, type(e).__name__, e))
        else:
            bad.append("%s 闸门不在位：被放行了" % kind)
        finally:
            del sink[n0:]
    try:
        r = shutil.which(NO_EXEC[0])
    except BaseException as e:
        bad.append("which 闸门抛了 %s（%s）" % (type(e).__name__, e))
    else:
        if r is not None:
            bad.append("which(%r) 没有答 None——NO_EXEC 的屏蔽不在位" % NO_EXEC[0])
    WHICH_ASKED.clear()
    WHICH_ASKED.update(asked0)       # 自检的这一问不算数：真实查询过的记录原样留着
    _tool_dir_selftest(bad)          # 工具目录闸门（装上了才试；见文件头）
    return bad


ROOT = None          # 由 _bootstrap 设（只在 __main__ 里跑）


def _bootstrap():
    """真正的子进程才做：定位工程根（变异用例从沙箱副本导入）、插到 sys.path 最前、
    设血缘标记。放在函数里而不是模块顶层——父进程会按路径加载本文件取常量，顶层的
    ``os.environ.get("FC_ROLE_ROOT")`` 在父进程环境里碰巧有值时，会把别的根插到
    pytest 的 sys.path[0]。"""
    global ROOT
    ROOT = (os.environ.get("FC_ROLE_ROOT") or
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    sys.path.insert(0, ROOT)
    # 测试身份血缘标记（第二道，不依赖「argv[0] 在 tests/ 下」那一条判定对不对）
    os.environ["FC_TEST_CHILD"] = "1"

ROLES = ("main", "worker", "inline")

# 在插件 setup 里注册、不在 blueprints 里声明的蓝图：{蓝图名: 所属插件名}。
# 父测试要求「实际挂载比声明多出来的恰好是这一份」——再冒出一个就红，由人决定是
# 补进声明、还是登记成新的例外。tests/test_backend_import_all.py 的清单推导也用它。
SETUP_REGISTERED = {"web_tabs": "net"}


def _sibling():
    """按路径加载同目录的 import_all_child.py（顶层只有常量与函数定义，无副作用）。"""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "import_all_child.py")
    spec = importlib.util.spec_from_file_location("_import_all_child", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _w5(st):
    """行为不变式：会话启动时对 doc_tools 的那一串调用，在**真实进程**里、入口走完
    之后原样走一遍（src/harness/session.py::_doc_env）。main 与 worker 都走：P1 的
    形态是「同一段代码只在 worker 里失败」（跨进程的按需依赖在 worker 里查不到主
    进程侧的能力），两边都有结果才分得清是哪一边的问题。

    - ``target_root`` 必须显式给沙箱内的路径：测试身份下不给会抛 SyncRefused
      （设计如此，防止写用户真实的技能目录）。
    - 本进程没有内部密钥（``FC_INTERNAL_SECRET`` 不在环境里），``in_worker()`` 为假：
      register_token 走本进程的表、不发网络请求。经主进程的那条分支由
      tests/test_doc_tools.py 里打桩的用例管，这里验不到。
    - ``build_env`` 在 docenv 没做好时不设 FC_DOC_ENV、也不抛——所以验的是「不抛」，
      注入了什么归 test_doc_tools.py。它算的离线资源落点同样指到沙箱里：拼环境会先补放
      LibreOffice 自带的运行库（res_boot.applocal_crt，2026-12-07 起），用真的落点就写到了
      用户真实的工具目录里（漏了这一步由 _install_tool_dir_gate 报出来）。
    只记录结果与异常文本，判断留给父进程。"""
    from src.doc import doc_tools as dt

    out = {}
    target = tempfile.mkdtemp(prefix="role-w5-skills-")   # 本进程的 tmp_<进程号> 下（沙箱内）
    try:
        r = dt.sync_skills(target_root=target)
        out["sync"] = {k: r.get(k) for k in
                       ("target", "paths", "synced", "updated", "skipped", "errors",
                        # 没落位的其余几种去向：父进程判「首次同步为什么没全部落位」时要点名
                        "disabled", "local_modified", "conflicts")}
    except BaseException as e:
        out["sync"] = {"crashed": "%s: %s" % (type(e).__name__, e)}
    try:
        tok = dt.register_token("role-smoke-%d" % os.getpid())
        out["token_len"] = len(tok or "")
    except BaseException as e:
        tok, out["token_crashed"] = None, "%s: %s" % (type(e).__name__, e)
    # 落点指到沙箱里只换最底下那一层（res_boot.app_dir）：runtime_root → _res_boot 这条
    # 依赖链原样被走到，查表落空的形态下 build_env 照样失败、照样被下面判出来
    rb = dt._res_boot()
    real_app_dir = rb.app_dir if rb is not None else None
    if rb is not None:
        rb.app_dir = lambda: target               # 只算路径，不必存在
    try:
        env = dt.build_env(token=tok or None, base_env=dict(os.environ))
        out["env_keys"] = sorted(env) if isinstance(env, dict) else repr(type(env).__name__)
    except BaseException as e:
        out["build_env_crashed"] = "%s: %s" % (type(e).__name__, e)
    finally:
        if rb is not None:
            rb.app_dir = real_app_dir
        try:
            st._fc_test_rmtree(target)
        except Exception:
            pass
    return out


def _load_list(path):
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


def run(role, out_path, probes_path, behavior_path=""):
    res = {"pid": os.getpid(), "role": role, "root": os.path.realpath(ROOT)}
    code = 1
    st = sib = None
    try:
        import src.app_state as st
        import src
        res.update(isolated=bool(st.FC_TEST_ISOLATED),
                   # 被导入的 src 包实际在哪：证明「从真实工程导入」还是「从沙箱副本导入」
                   src_file=os.path.realpath(getattr(src, "__file__", "") or ROOT),
                   state_dir=os.environ.get("FC_STATE_DIR"),
                   tmpdir=tempfile.gettempdir(),
                   data_dir=st.DATA_DIR, home_dir=st.HOME_DIR, config_file=st.CONFIG_FILE,
                   user_home=os.path.expanduser("~"))
        if not res["isolated"]:
            res["aborted"] = "非测试身份——未导入任何业务模块"
        elif role not in ROLES:
            res["aborted"] = "未知角色 %r（须为 %s）" % (role, "/".join(ROLES))
        else:
            from src.core import capability, registry
            from src.core.plugin import mounted_names

            sib = _sibling()
            probes = _load_list(probes_path) or []
            behavior = _load_list(behavior_path) if behavior_path else None
            # 入口导入之前先取一次快照：app_state / core 自己的导入不算到入口头上
            before = sib.worker_only_loaded(sys.modules)
            if role == "worker":
                worker_app = importlib.import_module("src.worker_app")
                app = worker_app.build_app()
            else:
                srv = importlib.import_module("src.server")
                app = srv.app
                res["offload"] = bool(srv.CLAUDE_OFFLOAD)
            # 入口走完之后这个标记必须仍然没被设过（被设了 = 环境里有残留，或者入口
            # 把自己当成了真应用实例：自动登录 / 代理自启 / 机器人互踢都在这个门内）
            res["app_boot"] = os.environ.get("FC_APP_BOOT")
            res["plugins"] = sorted(mounted_names(app))
            res["caps"] = sorted(capability.provided())
            res["owners"] = capability.owners()
            res["load_errors"] = registry.load_errors()
            res["blueprints"] = [bp.name for bp in app.iter_blueprints()]
            if role == "main":
                # M4：主进程导入 src.server 不得连带导入 worker 专属模块（worker /
                # inline 本来就该导入它们，报了只会误导）
                res["worker_only_dragged"] = sorted(sib.worker_only_loaded(sys.modules) - before)
            res["rules"] = sorted(r.rule for r in app.url_map.iter_rules())
            # URL 明细给「URL 归属与路由清单」用（tests/test_role_routes.py）：
            # 处理函数名是路由清单快照的稳定键之一——蓝图拆分时 endpoint 的前缀会变
            # （api_connect → term.api_connect），函数名不变
            res["url_map"] = [{
                "rule": str(r),
                "methods": sorted(r.methods - {"HEAD", "OPTIONS"}),
                "endpoint": r.endpoint,
                "handler": getattr(app.view_functions.get(r.endpoint), "__name__", None),
            } for r in app.url_map.iter_rules()]
            res["probes"] = {}
            res["probe_ms"] = {}        # 每条探活的耗时：定位会联网 / 起外部命令的接口
            client = app.test_client()
            # ---- 入口之后的步骤（探活 / W5 / 行为触发）----
            # 任何一步抛了只记 after_entry_error，不冒充「入口崩溃」。第 4 层移走一个域时
            # 入口走得好好的，W5 的第一行 `from src.doc import doc_tools` 却会因为 doc 不在
            # 而抛——记成 crashed 的话，「入口不崩溃」这条不变式就会得出相反的结论。
            try:
                # 工具目录闸门要等业务模块导入之后才装得上（见文件头）；它的自检跟着补跑
                # 一次，问题并进「装好后」——那一次跑在入口之前，当时这道闸门还不存在
                NOW["phase"] = "装闸门"
                _install_tool_dir_gate()
                SELFTEST["before"] = list(SELFTEST["before"] or []) + _gate_selftest()
                NOW["phase"] = "探活"
                for path in probes:
                    NOW["probe"] = path
                    _t0 = time.perf_counter()
                    try:
                        res["probes"][path] = client.get(path).status_code
                    except Exception as e:
                        res["probes"][path] = "%s: %s" % (type(e).__name__, e)
                    res["probe_ms"][path] = int((time.perf_counter() - _t0) * 1000)
                NOW["probe"], NOW["phase"] = None, "W5"
                # FC_ROLE_NO_W5=1：这一轮不验 W5（第 4 层移走一个域的用例——那验的是「其余照常起」）
                if role in ("main", "worker") and os.environ.get("FC_ROLE_NO_W5") != "1":
                    res["w5"] = _w5(st)      # 两边都走，见 _w5 的说明
                if behavior is not None:
                    # 行为阶段（第 3 层）：触发器按路径加载——变异用例里 src 来自沙箱副本，
                    # 触发器本身始终是工程里的这一份
                    spec = importlib.util.spec_from_file_location(
                        "_role_triggers", os.path.join(
                            os.path.dirname(os.path.abspath(__file__)), "role_triggers.py"))
                    trig = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(trig)
                    NOW["phase"] = "行为触发"
                    res["behavior"] = trig.run_plan(behavior, st, app, client)
            except BaseException as e:
                phase = NOW.get("phase")       # 先取再清：清完再取，失败的是哪一步就丢了
                NOW["phase"] = None
                res["after_entry_error"] = [phase, type(e).__name__, str(e)[:600]]
            # 行为阶段之后再自检一次：业务模块的导入期或某个第三方库可能把入口换掉
            # （monkeypatch），那之后「blocked 为空」就不再说明什么
            SELFTEST["after"] = _gate_selftest()
            code = 0
    except BaseException as e:          # 任何形式的失败都要报出来，不让子进程静默死掉
        res["crashed"] = [type(e).__name__, str(e)[:600]]
    finally:
        # 没执行到的时机如实写「没执行到」而不是留 None：入口在此之前就崩了的话，
        # 父进程要看到的是「自检没跑完」，而不是子进程在这里再抛一个 TypeError、
        # 连结果都没写出来
        res["gate_selftest"] = {k: list(v) if v is not None else ["没有执行到（入口在此之前就崩了）"]
                                for k, v in SELFTEST.items()}   # 必须自报
        res["blocked"] = [list(x) for x in BLOCKED]      # 必须自报：没报父进程不出结论
        res["net_blocked"] = [list(x) for x in NET_BLOCKED]   # 同上
        res["tool_dir_blocked"] = [list(x) for x in TOOL_DIR_BLOCKED]   # 同上
        res["tool_dir_gate"] = _TOOL_GATE["on"]         # 这道闸门装上了没有（res 域不在时为假）
        # 下面两项 gate() 不读：denied_known 由 role_runner.check_external_registry 消费
        # （KNOWN_EXTERNAL 不许过期——缺了它当空集、全部判过期，是 fail-safe 的那一边）；
        # which_asked 只是诊断（NO_EXEC 里的名字被真实查询过没有——装了内置运行时的机器上
        # 入口期根本不查 node），回答「这台机器上走没走那条探测路」
        res["denied_known"] = sorted(DENIED_KNOWN)
        res["which_asked"] = sorted(WHICH_ASKED)
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=1)
        finally:
            if st is not None:
                try:
                    if sib is not None:
                        sib._cleanup_own_sandboxes(st)
                    else:               # 连 import_all_child 都没加载到：只清名字带本进程号的
                        me = str(os.getpid())
                        for env in ("TMPDIR", "FC_STATE_DIR"):
                            path = os.environ.get(env)
                            if path and os.path.basename(path) in ("tmp_" + me, "fc_test_state_" + me):
                                st._fc_test_rmtree(path)
                except Exception:
                    pass
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(code)             # 强制退出：不让模块留下的非 daemon 线程挂住测试


if __name__ == "__main__":
    if len(sys.argv) < 3 or len(sys.argv) > 5:
        print("用法：python tests/helpers/role_child.py <main|worker|inline> <结果文件> "
              "[探活清单.json] [行为清单.json]", file=sys.stderr)
        sys.exit(2)
    _bootstrap()
    _install_gates()
    SELFTEST["before"] = _gate_selftest()
    run(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "",
        sys.argv[4] if len(sys.argv) > 4 else "")
