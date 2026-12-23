# -*- coding: utf-8 -*-
"""应用共享状态与配置工具。
集中管理跨模块共享的全局状态（连接表/AI 订阅/日志索引/MCP 调用记录/序列号）
及路径常量、配置/命令库读写、序列号生成。各功能模块从此 import。
"""
import os, sys, json, threading, itertools, time

# ---- 测试进程自动隔离 ----
# 必须在任何路径定义之前执行。
# 为什么需要：config 现在住在数据目录里，而源码形态下默认数据目录就是
# **项目根\\data**——任何导入 app_state 的测试都会在那儿读写真实的开发
# 配置。tests/conftest.py 只在 pytest 下加载；本项目多数测试是
# `python tests/xxx.py` 直接跑的（21 个带 __main__），那条路径上没有任何
# 隔离。所以由 app_state 自己认「我是不是在被测试」，是就把 FC_STATE_DIR
# 指到工程内的 .temp\——自举链各处已认这个开关（锚点、默认数据目录、不读
# 历史位置、不写指针）。临时文件（tempfile 与 TMPDIR/TEMP/TMP）也一并钉
# 进去，见 _fc_test_isolation 末段。
# 判定依据（任一成立即是测试）：
#   ① 启动脚本在项目的 tests\\ 目录下，或 pytest 设了 PYTEST_CURRENT_TEST；
#   ② 环境里有 FC_TEST_CHILD——测试进程传下来的血缘标记。
# 正常运行（run.bat / exe / src\\main.py）不满足任一条，零影响。
# 显式已设 FC_STATE_DIR 的，尊重不改。
#
# 【血缘标记能管什么、管不了什么】
# 能管：父进程**已经导入过 app_state**（于是已被标记）之后再起的子进程，
#       不论 argv[0] 是什么（`python -c`、其它脚本）都认得出。
# 管不了：测试文件自己不导入 app_state、却用 `python -c` 起子进程——
#       父进程从未被标记，子进程 argv[0] 是 "-c" 又认不出来，于是子进程
#       以「正常运行」身份读真实的锚点 config、把指针写进真实的 %APPDATA%
#       （tests/test_harness_version.py 踩过）。这类测试必须自己声明一次
#       血缘标记。
# 所以：**隔离是否成立不能靠机制推定，要由子进程自报路径来验证**。


def _fc_under(p, root):
    """p 是否就是 root、或在 root 之下（两边都归一化真实路径与大小写）。"""
    _p = os.path.normcase(os.path.realpath(p))
    _r = os.path.normcase(os.path.realpath(root))
    return _p == _r or _p.startswith(_r + os.sep)


def _fc_test_scratch_root():
    """测试落盘的根目录（只在测试进程里调用）。

    用户令「以后不允许放C盘跑任何测试」——测试的沙箱、临时文件、缓存、
    日志一律不得落在 C 盘。绝不能建在 tempfile.gettempdir() 下（那是 C 盘
    的系统临时目录）：直接跑 `python tests\\xxx.py`、pytest、pre-push 门禁
    都会在那儿建目录，进程被杀或异常退出就留下残骸。

    位置：环境变量 FC_TEST_TMP 指哪就落哪（要放 D:\\AI_PROJECT\\test 之类
    的外部位置时用）；没设就是工程内的 .temp\\。建不出来就报错停下，
    **不回退系统临时目录**——宁可测试起不来，也不往 C 盘写。
    为什么是点开头的 .temp 而不是 temp：pytest 默认不进点开头的目录。测试
    残骸里难免有 test_*.py，目录叫 temp 的话，下一轮裸跑 pytest 会把上一轮
    的残骸当测试收集进来。.temp\\ 已被 .gitignore 忽略，可随时整个删掉。
    """
    _v = (os.environ.get("FC_TEST_TMP") or "").strip()
    if _v:
        _root = os.path.abspath(os.path.expanduser(_v))
    else:
        _root = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".temp")
    # 指到系统临时目录里也不行——那正是这次要避开的地方（火绒就是在那儿隔离了
    # 测试副本里的 server.py）。先判再建：判下来就一个字节都不往那儿写。
    try:
        import tempfile as _tf0
        _sys_tmp = _tf0.gettempdir()       # 此刻还没被改，取到的就是系统临时目录
    except Exception:
        _sys_tmp = None
    if _sys_tmp and _fc_under(_root, _sys_tmp):
        raise RuntimeError(
            "测试落盘目录在系统临时目录里：%s。按 2026-11-26 用户令，测试不得在 C 盘"
            "（系统临时目录）留任何文件；请把环境变量 FC_TEST_TMP 指向别处，或不设它"
            "（默认落工程内的 .temp\\）。" % _root)
    try:
        os.makedirs(_root, exist_ok=True)
        # 真写一次再删，不问 os.access：Windows 上它对目录的 W_OK 并不可靠
        # （目录的只读属性本来就挡不住写入，ACL 拒绝又查不出来）
        _probe = os.path.join(_root, ".w-%d" % os.getpid())
        os.mkdir(_probe)
        os.rmdir(_probe)
    except OSError as _e:
        raise RuntimeError(
            "测试落盘目录不可用：%s（%s）。按 2026-11-26 用户令，测试不得使用"
            "系统临时目录（C 盘）；请修好该目录，或设环境变量 FC_TEST_TMP 指向"
            "一个可写的非 C 盘目录。" % (_root, _e))
    return _root


def _fc_close_files_under(path):
    """关掉本进程里握着 path 下文件的句柄——测试沙箱退出即清的前置步骤。
    Windows 上打开着的文件删不掉，而进程退出时清理回调跑在别的收尾动作
    前面，句柄还开着。只关路径确实落在 path 下的，别处的一个不碰。"""
    import logging
    # ① 日志：FileHandler 都登记在 logging 的全局表里（server_errors.log 那类）
    _lst = getattr(logging, "_handlerList", ())
    _items = list(_lst.keys()) if hasattr(_lst, "keys") else list(_lst)
    for _it in _items:
        _h = _it() if callable(_it) else _it
        _bf = getattr(_h, "baseFilename", None)
        if _bf and _fc_under(_bf, path):
            try:
                _h.close()
            except Exception:
                pass
    # ② 裸文件描述符：os.open 的常开 fd（eventlog.store 的 .wseq 就是）没有
    #    登记表，只能把描述符逐个问一遍「你指向哪」。0/1/2 是标准流，从 3 起；
    #    CRT 的描述符上限 8192。取不到路径的（管道、设备）跳过。
    try:
        import msvcrt
    except ImportError:
        return                          # 非 Windows：没有这一步
    import ctypes
    from ctypes import wintypes
    _g = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    _g.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    _g.restype = wintypes.DWORD
    _buf = ctypes.create_unicode_buffer(32768)
    for _fd in range(3, 8192):
        try:
            _hnd = msvcrt.get_osfhandle(_fd)
        except OSError:
            continue                    # 没这个描述符
        if not _g(_hnd, _buf, len(_buf), 0):
            continue
        _t = _buf.value
        if _t.startswith("\\\\?\\UNC\\"):
            _t = "\\\\" + _t[8:]
        elif _t.startswith("\\\\?\\"):
            _t = _t[4:]
        if _fc_under(_t, path):
            try:
                os.close(_fd)
            except OSError:
                pass


def _fc_test_rmtree(path):
    """测试沙箱退出即清（atexit）。删不掉的原因有三类，少一手就堆残骸：
      ① 日志句柄还开着（logging 的 FileHandler）；② 常开的文件描述符
         （os.open 的 .wseq）；③ 只读文件（git 的松散对象落盘即只读，Windows
         上 unlink 必失败）。另外杀软/索引器刚扫到新文件时会短暂占用，短重试。
    全程吞异常：清理失败不许影响进程退出。"""
    import gc
    import shutil
    import stat
    import time
    try:
        gc.collect()                    # 循环引用里的文件对象也放掉
        _fc_close_files_under(path)
        if _fc_under(os.getcwd(), path):
            os.chdir(os.path.dirname(path))    # Windows 上删不掉进程的当前目录
    except Exception:
        pass

    def _writable_retry(f, p, exc):
        if isinstance(exc, PermissionError):
            try:
                os.chmod(p, stat.S_IWRITE)     # 去掉只读再来一次
                f(p)
                return
            except OSError:
                pass
        raise exc                        # 其余交给下面的短重试

    for _ in range(6):
        try:
            shutil.rmtree(path, onexc=_writable_retry)
            return
        except OSError:
            if not os.path.exists(path):
                return
            time.sleep(0.2)


def _fc_test_isolation():
    if os.environ.get("FC_TEST_CHILD"):
        _is_test = True
    else:
        _argv0 = os.path.normcase(os.path.abspath(sys.argv[0] or "."))
        _tests_dir = os.path.normcase(
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "tests"))
        # pytest：`python -m pytest` 时 argv[0] 是 pytest 包里的 __main__.py；
        # `pytest`/`py.test` 命令时 argv[0] 以 pytest.exe / py.test.exe 结尾。
        # PYTEST_CURRENT_TEST 只在**每条用例执行期间**存在——收集阶段导入
        # 测试模块时还没设，而测试模块正是在那时导入 app_state 的，所以
        # 光靠它挡不住。
        _a0 = _argv0.replace("/", os.sep)
        _pytest = (_a0.endswith(os.sep + "pytest" + os.sep + "__main__.py")
                   or _a0.endswith(os.sep + "pytest.exe")
                   or _a0.endswith(os.sep + "py.test.exe")
                   or bool(os.environ.get("PYTEST_CURRENT_TEST")))
        _is_test = (_argv0 == _tests_dir
                    or _argv0.startswith(_tests_dir + os.sep)
                    or _pytest)
    if _is_test:
        os.environ["FC_TEST_CHILD"] = "1"      # 血缘标记：传给所有后代进程
    if not _is_test:
        return False
    _scratch = _fc_test_scratch_root()
    # 显式已设 FC_STATE_DIR 的，尊重不改（只钉临时文件，见下）
    if not os.environ.get("FC_STATE_DIR"):
        _root = os.path.join(_scratch, "fc_test_state_%d" % os.getpid())
        os.makedirs(os.path.join(_root, "data"), exist_ok=True)
        os.environ["FC_STATE_DIR"] = _root
        # 测试沙箱退出即清，不堆残骸（删不掉的三类原因见 _fc_test_rmtree）
        try:
            import atexit as _ae
            _ae.register(_fc_test_rmtree, _root)
        except Exception:
            pass
    # 临时文件一并钉进工程内（用户令）。只改 FC_STATE_DIR 不够：
    # 测试里的 tempfile、pytest 的 tmp_path、测试起的子进程，认的都是
    # tempfile.gettempdir() / TMPDIR / TEMP / TMP——不改就还去 C 盘。
    #   · 本进程：直接改 tempfile.tempdir。哪怕 gettempdir() 已被别的模块
    #     调用过、缓存了系统临时目录，也会被这里覆盖。
    #   · TMPDIR 给认它的程序（Python 自己、Git Bash），TEMP/TMP 给 Windows
    #     原生程序；只继承 TEMP/TMP 的子进程（tests/test_harness_ask_mcp.py
    #     的 _probe_env 就只留这两个）也落进来。
    #   · TEMP/TMP 指向**常驻**的 tmp\，TMPDIR 指向本进程**专用**的
    #     tmp_<进程号>。前者不随本进程退出而删——否则父进程先走一步后，还
    #     活着的子进程发现候选目录没了，会退回系统临时目录（C 盘）。专用
    #     目录退出即清，不堆残骸。
    import tempfile as _tf
    _tmp_shared = os.path.join(_scratch, "tmp")
    _tmp_own = os.path.join(_scratch, "tmp_%d" % os.getpid())
    try:
        os.makedirs(_tmp_shared, exist_ok=True)
        os.makedirs(_tmp_own, exist_ok=True)
    except OSError as _e:
        raise RuntimeError(
            "测试临时目录不可用：%s（%s）。按 2026-11-26 用户令，测试不得使用"
            "系统临时目录（C 盘）；请修好该目录，或设环境变量 FC_TEST_TMP 指向"
            "一个可写的非 C 盘目录。" % (_tmp_own, _e))
    os.environ["TMPDIR"] = _tmp_own
    os.environ["TEMP"] = _tmp_shared
    os.environ["TMP"] = _tmp_shared
    _tf.tempdir = _tmp_own
    try:
        import atexit as _ae
        _ae.register(_fc_test_rmtree, _tmp_own)
    except Exception:
        pass
    return True


FC_TEST_ISOLATED = _fc_test_isolation()

# ---- 路径常量 ----
# app_state 在 src/ 下，上溯两层到项目根（server/main 等也从 src/ 以 src.* 引用本模块）
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _resource_base():
    return getattr(sys, "_MEIPASS", BASE_DIR)
RES_DIR = _resource_base()

# ---- 锚点（用户令：config 搬进工具目录的 data，%APPDATA% 只留最基础的）----
# config.json 曾住 %APPDATA%\...\backend\：卸载器清除用户数据时连它一起删，
# 且它不在任何备份流程里——丢了只能靠运气找回。
# 现行口径（用户令，最终版）：config.json **永远在 工具目录\data**。它是
# 「数据迁到了哪」的唯一记录者（config 里的 data_dir），所以自己不跟着数据走。
# 数据目录 = config 记的 data_dir（若那个目录存在且独立，见下方「数据目录」一节），
# 否则 工具目录\data。
# 没有指针文件、不读历史位置、不搬不借、不做兼容。详见下方「数据目录」一节。
# %APPDATA% 锚点只放最基础的东西：endpoint.json（服务发现，每轮重写）、
# 崩溃取证日志。
def _anchor_dir():
    _env = os.environ.get("FC_STATE_DIR")
    if _env:
        return _env
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "frontend-console-shell", "backend")


HOME_DIR = _anchor_dir()        # 锚点：endpoint.json 与取证日志，不放 config

def _app_dir():
    """应用目录（exe 所在目录 / 源码项目根）——**用户数据必须落这里**。

    打包形态下 `__file__` 是 `<app>/_internal/src/app_state.pyd`，BASE_DIR
    上溯两层得到 `<app>/_internal`——默认数据目录会变成
    `<app>/_internal/data`（真实事故：用户升完级凭据全没了，updater 的升级
    bat 只把 `<app>/data` 从备份搬回，那一层根本没有用户数据；旧数据还静静
    躺在 `_internal/data` 里）。
    所以 frozen 一律用 exe 所在目录；源码运行仍用项目根（两者 BASE_DIR 相同
    时行为不变）。"""
    if getattr(sys, "frozen", False):
        try:
            return os.path.dirname(os.path.abspath(sys.executable))
        except Exception:
            pass
    return BASE_DIR


APP_DIR = _app_dir()

# ---- 工程内资源目录常量 ----
# 为什么集中在这里：「谁去哪找资源」钉成常量——各处各写
# `os.path.join(BASE_DIR, "vendor")` / `dirname(__file__)` 上溯的话，搬家漏改
# 一处就是**静默失效**（nav_index 的 RG_EXE 栽过）。
# 口径：源码形态是项目根下的目录；打包形态是 `_internal`（PyInstaller 的
# `_MEIPASS`）下的目录——两者恰好都是 RES_DIR 指向的那一层。
# **别用 APP_DIR**：那是 exe 所在目录，装的是用户数据，打包形态下
# `web/ico/vendor/skills/docenv` 不在那儿，在 `_internal` 里。
WEB_DIR = os.path.join(RES_DIR, "web")
ICO_DIR = os.path.join(RES_DIR, "ico")
VENDOR_DIR = os.path.join(RES_DIR, "vendor")
SKILLS_DIR = os.path.join(RES_DIR, "skills")
DOCENV_DIR = os.path.join(RES_DIR, "docenv")
OFFLINE_DIR = os.path.join(RES_DIR, "offline_assets")
# 随安装包自带的运行时（现只有 Node.js / npm，在 runtime\node\）：打包前由
# tools/fetch_runtime.py 备好、spec 原样收进 _internal\runtime\。哪个运行时在哪个
# 子目录由 src/res/catalog.py 说（它不 import 本模块，所以那边写的是相对目录名）
RUNTIME_DIR = os.path.join(RES_DIR, "runtime")


# ---- 各域落在数据目录根级的小文件（声明式清单）----
# 底座有三处要知道「哪些文件名算某个域的数据」：旧数据目录里有没有有价值的数据
# （本模块导入期就用）、凭据镜像备份哪些、哪些算真凭据（sys/cred_mirror）。文件名属于
# 各域——内网凭据的文件名更是发行版开关要裁掉的东西，不能写死在底座。约定：域在
# 自己目录下放 data_files.json：
#     {"user_data": [...], "mirror": [...], "credentials": [...]}
# 三栏都是数据目录根级的文件名（纯文件名，不带目录）。底座**只读这个文件、不 import
# 任何域**——所以导入期与两个进程里都取得到；域目录不在（对外发行版裁掉）时为空。
# 进包：与 _hiklink_his.blob 同一条路（spec 的 datas，「源文件在才带」）。
_DOMAIN_MANIFEST = "data_files.json"
_MANIFEST_KINDS = ("user_data", "mirror", "credentials")


def domain_data_files(kind):
    """全部域的 data_files.json 里 kind 那一栏的文件名并集（排序后的元组）。

    每次调用都重新读（文件很小，调用点都在启动期）——不缓存，域目录在不在
    以调用那一刻为准。清单读不出来 / 格式不对：告警并跳过那一份，不拖垮启动；
    栏目名不认识是调用方写错了，直接抛。"""
    if kind not in _MANIFEST_KINDS:
        raise ValueError("domain_data_files 不认识栏目 %r（只能是 %s）" % (kind, _MANIFEST_KINDS))
    out = set()
    # 各域目录的父目录 = 项目根下的 src（app_state.py 自己就躺在那里；不在这里另写一层
    # dirname(__file__)——tests/test_app_state_path_formula.py 钉着本文件的「由 __file__
    # 推目录」只许两层）
    src_dir = os.path.join(BASE_DIR, "src")
    try:
        doms = sorted(os.listdir(src_dir))
    except OSError:
        return ()
    for dom in doms:
        p = os.path.join(src_dir, dom, _DOMAIN_MANIFEST)
        if not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8-sig") as f:
                names = json.load(f)[kind]
            ok = isinstance(names, list) and all(
                isinstance(n, str) and n and n not in (".", "..")
                and "/" not in n and "\\" not in n and ":" not in n for n in names)
            if not ok:
                raise ValueError("%r 栏不是一列纯文件名" % kind)
        except Exception as e:
            import logging
            logging.getLogger("app_state").warning(
                "域 %s 的 %s 读不出来，它的数据文件名按没有处理：%r", dom, _DOMAIN_MANIFEST, e)
            continue
        out.update(names)
    return tuple(sorted(out))


# ---- 数据目录迁移的补绑登记 ----
# 迁移（res/data_routes._do_data_dir_migrate）之后，各模块里按值固化的路径要改指新
# 目录。这些模块分属各个域，其中有的域是发行版可裁剪的——迁移实现不逐个 import
# 它们（那是编译期绑定，删得掉目录删不掉 import），改由各域在模块导入时登记自己的
# 回调。域不在就没有登记；回调抛异常只告警，不打断迁移。
_DATA_DIR_REBINDS = []


def register_data_dir_rebind(fn):
    """登记「数据目录迁移后改绑路径」的回调：fn(新数据目录)。各域模块导入时调用，
    返回 fn 本身（可直接当装饰器）。"""
    if not callable(fn):
        raise TypeError("register_data_dir_rebind 要一个可调用对象")
    _DATA_DIR_REBINDS.append(fn)
    return fn


def run_data_dir_rebinds(target):
    """逐个执行已登记的补绑，返回 (成功数, [(函数名, 异常)])。一个失败不影响其余。"""
    done, failed = 0, []
    for fn in list(_DATA_DIR_REBINDS):
        try:
            fn(target)
        except Exception as e:
            failed.append((getattr(fn, "__name__", repr(fn)), e))
        else:
            done += 1
    if failed:
        import logging
        for name, e in failed:
            logging.getLogger("app_state").warning(
                "数据目录迁移后的补绑失败 %s：%r（该模块仍指着旧目录）", name, e)
    return done, failed


def _looks_like_user_data(p):
    """判断目录里是否有**有价值的**用户数据（凭据/命令库/笔记）。

    用于区分「真空目录」与「曾经装过数据的旧位置」。判据刻意不收 logs/
    webview_cache/nav/skill_cache —— 它们要么每次启动必建（空 logs/ 会让
    任意同名目录都被认成「有数据」，进而触发搬几百 MB 的误判），要么可
    再生——旧版 _internal/data/logs 足以让归位逻辑在导入期同步搬 797MB，
    违反「不许拖慢启动」。

    域自己的数据文件（各域 data_files.json 的 user_data 栏）也算——底座不写死
    它们的文件名。

    定义必须早于 DATA_DIR 的顶层判定（_app_dir 的兜底要调用它）——Python
    顶层按执行顺序解析名字，放后面会被 try/except 静默吞成 no-op。"""
    for name in ("cmdlib.json", "proxy_state.json", "retry_config.json",
                 "skill_meta.json", "pw_pending_del.json") + domain_data_files("user_data"):
        if os.path.exists(os.path.join(p, name)):
            return True
    # 笔记目录：空目录不算（用户可能只是打开过工具没写过笔记）
    files = os.path.join(p, "files")
    try:
        if os.path.isdir(files) and os.listdir(files):
            return True
    except OSError:
        pass
    return False


def _default_data_dir():
    """数据目录（日志/笔记/缓存）默认值。用户定调：
    - 未指定路径 → 统一在工具目录下建英文名文件夹 data（源码=项目根\\data，
      exe=exe 旁\\data），所有数据都进这里，备份工具目录即备份全部数据
    - 不允许临时目录——工具目录不可写时不偷偷落到别处（凭据会散落两处，
      同事机实锤踩坑），保持指向工具目录并记录告警：登录等写盘操作会
      显式报错，引导用户把工具挪到可写目录
    - 默认值是 `工具目录\\data`。实际数据目录由 _resolve_data_dir
      决定：config 记了 data_dir、那个目录存在、且不是盘符根、不与这里套在一起，
      就用它，否则才落到这里。
    候选目录用 APP_DIR（exe 旁）而非 BASE_DIR（打包版指向 _internal/）
    ——见 _app_dir 的注释。

    【隔离态】FC_STATE_DIR 已设时，默认数据目录 = <FC_STATE_DIR>\\data。
    这个开关必须管住全部路径（锚点、数据目录、临时文件），隔离才算成立
    ——只管锚点时，测试进程仍把 config 读写到真实的项目根\\data（实锤：
    在项目根 data\\ 留下过被洗成 2 个键的 config 残片）。"""
    _iso = os.environ.get("FC_STATE_DIR")
    cand = os.path.join(_iso, "data") if _iso else os.path.join(APP_DIR, "data")
    try:
        os.makedirs(cand, exist_ok=True)
        # 真实写测试替代 os.access——W_OK 在受控目录/网络盘上会误报可写
        probe = os.path.join(cand, ".wprobe")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
    except Exception as e:
        import logging
        logging.getLogger("app_state").error(
            "数据目录不可写：%s（%s）——请把工具移到可写目录后重启，"
            "登录/凭据等写盘操作将失败", cand, e)
    return cand

def _bootstrap_anchor():
    """导入期引导：只确保锚点目录存在（endpoint.json 与取证日志的落点）。
    config 本体在数据目录里，锚点不承载它。
    FC_STATE_DIR 隔离态下同样只建目录，不碰任何历史位置的文件。"""
    try:
        os.makedirs(HOME_DIR, exist_ok=True)
    except Exception:
        pass


# ---- config：只住在工具目录的 data 里，别无分号 ----
# 【用户令，最终版，不再改】
#   config.json 就在 工具目录\data\config.json。
#   不从任何别处读、不从任何别处搬、没有指针、不看历史位置、不考虑兼容。
#   没有它就以空配置起步；坏了自己用同目录的副本恢复。
# 越复杂的找回逻辑越多机会找错：旧方案（指针文件 + 多处历史位置 + 按可信度
# 挑）曾把用户 39 项设置覆盖成 2 项——它「去别处借了一份配置」，借到的是
# 垃圾。所以只剩一条规则。
#
# 备份（用户令「本身要有备份」）——全部在**工具目录\data** 里，和 config 本体
# 在一起（数据目录迁走后，备份不能跟着走——否则本体在工具目录、备份在 D 盘，
# 工具目录一坏两边都指望不上）：
#   config.json.bak                 上一版（cfg_commit 每次保存滚动留底）
#   data_backup\config.json         镜像副本（cred_mirror，保存后通知）
# 自愈顺序：config.json 坏 → .bak → data_backup 镜像；都救不了 → 空配置起步，
# 但先把坏文件复制留证（.bad-<时间>），不让它被下一次保存悄悄盖掉。


# 内容确实坏了的判据：只有解析失败才算坏。PermissionError、共享冲突
# （WinError 32，另一个进程正持有）、杀软扫描占用等**读取侧 IO 故障不算坏**——
# 文件内容可能是完好的。此处先定义：下方 _read_cfg_state 与后面的
# _cfg_read_strict / cfg_read 共用同一口径。
_CONFIG_CORRUPT_EXC = (json.JSONDecodeError, UnicodeDecodeError)
# 读侧 IO 故障重试次数（间隔递增 0.05/0.10/0.15s，合计 0.30s——杀软扫描
# 窗口量级）
_CONFIG_READ_TRIES = 4


def _read_cfg(p):
    # utf-8-sig：本仓库编辑链会产出带 BOM 的文件，裸 utf-8 会让 json.load 抛错
    with open(p, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def _cfg_bytes_ok(raw):
    """一段字节是不是「能用的配置」（合法 JSON 且顶层是对象）。用于决定
    要不要拿它覆盖 .bak 留底。"""
    try:
        return isinstance(json.loads(raw.decode("utf-8-sig")), dict)
    except Exception:
        return False


def _read_cfg_state(p):
    """三态读（与 _cfg_read_strict 同口径）。返回 (state, obj)：
      ("ok", dict) | ("missing", None) | ("corrupt", None) | ("io_error", None)
    io_error = 重试后仍读不到——**调用方不得把它当坏件处理**。
    corrupt = 解析失败，或合法 JSON 但顶层不是对象（数组/字符串/数字）——
    后面所有 .get() 都会炸，等同于坏文件。"""
    for i in range(_CONFIG_READ_TRIES):
        try:
            obj = _read_cfg(p)
        except FileNotFoundError:
            return "missing", None
        except _CONFIG_CORRUPT_EXC:
            return "corrupt", None      # 内容坏：重试没有意义
        except OSError:
            if i < _CONFIG_READ_TRIES - 1:
                time.sleep(0.05 * (i + 1))
            continue
        return ("ok", obj) if isinstance(obj, dict) else ("corrupt", None)
    return "io_error", None


def _preserve_bad_cfg(main):
    """坏件留证，返回「现场是否保住」（True=已留证或同内容留证早已存在）。

    文件名 config.json.bad-<时间>-<内容哈希前 12 位>：同一份坏件每次启动
    都会再进恢复路径，按内容哈希去重，不会无限堆 .bad-*。读不出坏件
    （IO 故障）时返回 False——调用方据此**不覆盖**，宁可本次用副本的内存
    内容，也不毁掉未能留证的现场。"""
    import hashlib as _hl
    import shutil as _sh
    try:
        with open(main, "rb") as f:
            raw = f.read()
    except OSError:
        return False
    tail = "-" + _hl.sha1(raw).hexdigest()[:12]
    d = os.path.dirname(main)
    try:
        for n in os.listdir(d):
            if n.startswith("config.json.bad-") and n.endswith(tail) \
                    and os.path.isfile(os.path.join(d, n)):
                return True                     # 同内容已留证
    except OSError:
        pass
    try:
        _sh.copy2(main, "%s.bad-%s%s" % (
            main, time.strftime("%Y%m%d-%H%M%S"), tail))
        return True
    except OSError:
        return False


def _selfheal_cfg():
    """读 工具目录/data/config.json；坏了按 .bak → data_backup 镜像 的顺序恢复。
    返回 dict。文件不存在 → {}。存在但坏且无处恢复 → {}（坏件已留证）。

    【恢复到的配置必须落盘】只在内存里用副本、盘上仍是坏文件的话，下一次
    保存会以坏文件为底——实测把配置洗成只剩新加的那 1 个键。所以：坏件留证
    成 .bad-<时间>-<哈希>，再把可用副本写回 config.json。

    【读不到 ≠ 坏】读侧 IO 故障（占用/权限/杀软扫描）一律**不动盘**、返回
    {}：把完好的现行配置判成损坏再用 .bak 覆盖，实测会把 '{"a":1,"b":2,
    "new":3}' 洗回 '{"a":1,"b":2}'，且因读不出坏件连 .bad 留证都没有。
    下一次 cfg_read 成功即拿回真实配置；期间任何写入都有 cfg_commit 的
    「配置骤减」护栏兜底。"""
    import logging
    import shutil as _sh
    main = CONFIG_FILE
    state, d0 = _read_cfg_state(main)
    if state == "ok":
        return d0                    # _read_cfg_state 已保证是 dict
    if state == "missing":
        return {}
    if state == "io_error":
        logging.getLogger("app_state").warning(
            "config.json 暂时读不到（占用/权限/杀软扫描），本次不动盘；"
            "读取恢复后自动回到真实配置")
        return {}
    # corrupt：解析失败，或合法 JSON 但顶层不是对象（数组/字符串/数字会让
    # 后面 .get() 抛 AttributeError——导入期崩溃）
    for cand in (main + ".bak", CONFIG_BACKUP_FILE):
        try:
            d = _read_cfg(cand)
        except Exception:
            continue
        if not isinstance(d, dict) or not d:
            continue
        if not _preserve_bad_cfg(main):
            logging.getLogger("app_state").warning(
                "config.json 损坏但坏件无法留证（读不出），本次不覆盖；"
                "内存暂用 %s 的内容", os.path.basename(cand))
            return d
        try:
            _sh.copyfile(cand, main)                           # 可用副本落盘
            logging.getLogger("app_state").warning(
                "config.json 损坏，已从 %s 恢复", os.path.basename(cand))
        except OSError:
            pass
        return d
    if _preserve_bad_cfg(main):
        logging.getLogger("app_state").warning(
            "config.json 损坏且没有可用的恢复副本，坏件已留证为 "
            "config.json.bad-<时间>-<哈希>；本次以空配置起步")
    return {}


_bootstrap_anchor()
# ============================================================
# 数据目录——只有一条规则（用户令，最终版，不再改）
#
#   config.json  永远在  工具目录\data\config.json   （不跟着数据走）
#   数据目录     = config 里记的 data_dir，若那个目录存在、且是一个独立的数据目录
#               否则 = 工具目录\data
#
# config.json 是「数据迁到了哪」的唯一记录者，所以它自己必须留在工具目录——
# 否则它跟着数据走了，就没人知道去哪找它。
# 不看任何别的位置，不做任何兼容，没有指针文件。没有 config 就空配置起步。
# 「独立的数据目录」= 不是盘符根、不与工具目录的 data 套在一起。迁移接口只认自己
# 选出来的目录，手改 config 绕得过它；而工具处处把数据目录整个当成自己的（清理按
# 它清、迁移把它整个拷走再 rmtree）——所以启动时就拒收，见 _resolve_data_dir。
# ============================================================
TOOL_DATA_DIR = _default_data_dir()            # 工具目录\data
try:
    os.makedirs(TOOL_DATA_DIR, exist_ok=True)
except Exception as e:
    import logging
    logging.getLogger("app_state").error(
        "数据目录创建失败：%s（%s）——请检查路径权限", TOOL_DATA_DIR, e)

CONFIG_FILE = os.path.join(TOOL_DATA_DIR, "config.json")   # 固定，不随数据目录走
# config 的镜像副本：固定在 工具目录/data/data_backup（不随数据目录迁走）
CONFIG_BACKUP_FILE = os.path.join(TOOL_DATA_DIR, "data_backup", "config.json")
_HOME_CFG = _selfheal_cfg()


def _same_dir(a, b):
    """两个路径是否指向同一目录（忽略大小写与斜杠写法——Windows 路径
    d:\\X 和 D:\\x 是同一个目录，直接比字符串会误判成不同）。"""
    try:
        return (os.path.normcase(os.path.abspath(a))
                == os.path.normcase(os.path.abspath(b)))
    except Exception:
        return False


def path_is_ancestor(ancestor, child):
    """ancestor 是 child 的上级目录（不含相等）。按 realpath 比，链接 / 联接的别名穿透着认；
    盘符根也是上级——它自带结尾分隔符，按「拼一个分隔符再比前缀」的写法会漏判。"""
    try:
        a = os.path.normcase(os.path.realpath(ancestor))
        c = os.path.normcase(os.path.realpath(child))
    except Exception:
        a = os.path.normcase(os.path.abspath(ancestor))
        c = os.path.normcase(os.path.abspath(child))
    return c != a and c.startswith(a if a.endswith(os.sep) else a + os.sep)


def same_real_dir(a, b):
    """a、b 是不是同一个目录（realpath、忽略大小写——链接 / 联接的别名也算同一个）。"""
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except Exception:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def is_drive_root(path):
    """path 是不是盘符根（E:\\ 这一层）。"""
    p = os.path.abspath(path)
    return os.path.dirname(p) == p


def overlaps_tool_data(path):
    """path 与工具目录的 data（TOOL_DATA_DIR）套在一起：一方是另一方的上级或下级。同一个目录
    不算——工具目录的 data 自己就是默认数据目录。"""
    return path_is_ancestor(path, TOOL_DATA_DIR) or path_is_ancestor(TOOL_DATA_DIR, path)


# config 记的 data_dir 在启动时被拒收的现场 {"dir", "why", "msg"}；没拒收过是 None。
# 导入期日志还没接上，这一份留给 GET /api/data_dir 原样带出去给迁移面板
DATA_DIR_REJECTED = None
_DATA_DIR_WHY = {
    "drive_root": "是盘符根",
    "overlaps_tool_data": "与工具目录的 data 套在一起",
}


def _data_dir_refusal(path):
    """path 不能当数据目录的理由（None = 可以）：盘符根，或与工具目录的 data 套在一起。
    启动拒收与数据目录迁移（预检、入口、终检、清旧目录）共用这一条判据——实现只留一份，
    两处各写一份迟早对不上。"""
    if is_drive_root(path):
        return "drive_root"
    if overlaps_tool_data(path):
        return "overlaps_tool_data"
    return None


def _data_dir_rejected_msg(path, why):
    """启动拒收 data_dir 时给用户看的那句话（日志与 GET /api/data_dir 同一份）。"""
    return ("config.json 里的 data_dir（%s）%s，本次启动没有认它，数据目录回到默认的 %s。"
            "请把 data_dir 改成一个独立的数据目录，或删掉这一项（就是默认的 %s）"
            % (path, _DATA_DIR_WHY[why], TOOL_DATA_DIR, TOOL_DATA_DIR))


def _resolve_data_dir():
    """config 记了 data_dir、那个目录存在且独立（见上）→ 用它；否则 工具目录\\data。
    目录不存在时不认：移动硬盘没插时若认它，后面 makedirs 会凭空造出
    一个空的数据目录，用户看到的就是「数据全没了」。
    盘符根、与工具目录的 data 套在一起的目录也不认（手改 config 进去的现场）：工具处处
    把数据目录整个当成自己的，认了它，下一次清理或迁移就是整个盘、整个工具目录的事。
    拒收只让本进程回落到默认目录，不改 config——那是用户写的记录，留着他才看得出改错了什么。"""
    global DATA_DIR_REJECTED
    dd = _HOME_CFG.get("data_dir")
    if not (isinstance(dd, str) and dd.strip() and os.path.isdir(dd)):
        return TOOL_DATA_DIR
    dd = os.path.abspath(dd)
    why = _data_dir_refusal(dd)
    if why is None:
        return dd
    DATA_DIR_REJECTED = {"dir": dd, "why": why, "msg": _data_dir_rejected_msg(dd, why)}
    import logging
    logging.getLogger("app_state").error(DATA_DIR_REJECTED["msg"])
    return TOOL_DATA_DIR


DATA_DIR = _resolve_data_dir()
STATE_DIR = DATA_DIR
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except Exception as e:
    import logging
    logging.getLogger("app_state").error(
        "数据目录创建失败：%s（%s）——请检查路径权限", DATA_DIR, e)
# 日志目录：config 旧 log_dir（老用户自定义过）> 数据目录/logs
DEFAULT_LOG_DIR = os.path.join(DATA_DIR, "logs")
# 命令库持久化（跨端口/重启保留）——数据目录内（备份数据目录即备份全部用户数据）。
CMD_LIB_FILE = os.path.join(DATA_DIR, "cmdlib.json")

DOWNLOAD_DIRNAME = "download"     # 默认下载目录的名字（数据目录下的子目录）


def download_default_dir():
    """默认下载目录 = 数据目录\\download（用户令：跟着数据目录走，迁移
    数据时一并带走；放工具目录下的话卸载器会连它一起删、隔离态也落不进沙箱）。"""
    root = DATA_DIR or ""
    return os.path.join(root, DOWNLOAD_DIRNAME) if root else None


def download_custom_dir():
    """用户在设置里手动指定的下载目录（config 的 download_dir）。
    没指定 / 空白返回 None = 用默认。"""
    try:
        v = str(_load_config().get("download_dir") or "").strip()
    except Exception:
        return None
    return v or None


def download_dir(create=False):
    """当前生效的下载目录：用户指定了就用它，否则 数据目录\\download
    （用户令：默认跟随数据目录，用户也可以手动另行指定）。

    每次调用都现读：数据目录迁移 / 用户改配置之后不残留旧路径。隔离态
    （FC_STATE_DIR）下 config 与数据目录都在沙箱里，这里不用再认隔离开关。
    create=True 时建目录；建不了返回 None——调用方据此降级，绝不偷偷落到别处。"""
    d = download_custom_dir() or download_default_dir()
    if not d:
        return None
    if create:
        try:
            os.makedirs(d, exist_ok=True)
        except Exception as e:
            import logging
            logging.getLogger("app_state").error(
                "下载目录创建失败：%s（%s）", d, e)
            return None
    return d


def download_dir_is_default():
    """当前下载目录是不是默认那个（数据目录\\download）。只有它才算「工具自己的
    下载文件夹」，才允许在设置里清理；用户手动指定的目录工具只往里存、不删——
    那里面可能有用户自己的文件。"""
    return download_custom_dir() is None

# ---- 用户数据写盘通知 ----
# 凭据镜像（cred_mirror）要「写盘就备份」，而不是定时轮询整个数据目录。
# app_state 不能反向 import cred_mirror（循环依赖），故留一个钩子表：
# cred_mirror 启动时注册回调，各写入点在落盘成功后调用 notify_user_file_written。

_write_hooks = []

def notify_user_file_written(name):
    """告知「数据目录下的某个用户文件刚写完」。回调异常一律吞掉——
    备份是尽力而为，绝不能因为备份失败影响正常写盘。"""
    for cb in _write_hooks:
        try:
            cb(name)
        except Exception:
            pass



def _merge_small_first(src_dir, dst_dir):
    """导入期同步搬**小凭据**（白名单 + 根级小 json），大目录留给后台。
    启动路径上几 KB 无感；几百 MB 的 nav/logs/webview_cache 绝不
    在这里动——凭据回来后用户立刻能用，其余数据后台慢慢搬。"""
    try:
        names = os.listdir(src_dir)
    except Exception:
        return
    for name in names:
        s = os.path.join(src_dir, name)
        d = os.path.join(dst_dir, name)
        try:
            if os.path.exists(d):
                continue
            if os.path.isdir(s):
                continue          # 目录一律留后台（files/logs/nav...）
            st_ = os.stat(s)
            if st_.st_size > 512 * 1024:
                continue          # 大文件也留后台
            _move_no_overwrite(s, d)
        except FileExistsError:
            continue              # 新位置已有 → 以它为准
        except Exception:
            continue


def _merge_dir_into(src_dir, dst_dir):
    """把 src_dir 的子项逐个搬进 dst_dir：目标已有同名 → **不覆盖**（新位置
    优先），跳过。返回 (搬入数, 失败数)。全部搬完且源目录空才删源目录。"""
    import shutil
    moved = failed = 0
    try:
        names = os.listdir(src_dir)
    except Exception:
        return 0, 0
    for name in names:
        s = os.path.join(src_dir, name)
        d = os.path.join(dst_dir, name)
        try:
            if os.path.exists(d):
                failed += 1        # 新位置已有 → 保留两者，不覆盖
                continue
            _move_no_overwrite(s, d)
            moved += 1
        except FileExistsError:
            failed += 1            # 并发创建：以新位置为准
        except Exception:
            failed += 1
    if not failed:
        try:
            if not os.listdir(src_dir):
                os.rmdir(src_dir)
        except Exception:
            pass
    return moved, failed


def _move_no_overwrite(src, dst):
    """搬运且**绝不覆盖目标**：shutil.move 对已存在目标会静默覆盖，exists
    判断与真正搬运之间的窗口能顶掉用户刚写的凭据。
    文件用 os.link 原子「不存在才创建」；不支持硬链接的盘回退 O_EXCL 复制。
    目录用 os.rename（Windows 下目标已存在会直接失败，不会覆盖）。

    **目录跨卷**：os.rename 跨盘符（C: → D:）抛 FileExistsError 之外的
    OSError(EXDEV)，调用方一口吞掉的话该目录永远迁不过去且每次启动重试
    （永动循环）。数据目录被指定到另一块盘是真实场景，目录 rename 失败时
    降级为递归「逐项 _move_no_overwrite + makedirs」，仍然绝不覆盖。
    """
    import shutil
    if os.path.isdir(src):
        try:
            # 不接 replace_retry：被安全软件占着而失败时，下面「逐项搬运」的降级结果
            # 等价（同样不覆盖），没必要在这儿等
            os.rename(src, dst)      # 目标存在 → 抛错，由调用方按「已有」处理
            return
        except FileExistsError:
            raise
        except OSError:
            # 跨卷（EXDEV）或无权限 rename：降级逐项搬运。目标已有同名的
            # 项跳过（绝不覆盖），不能让一个 FileExistsError 中断整个目录
            # ——否则排在它后面的项全部迁不过去。
            os.makedirs(dst, exist_ok=True)
            leftover = False
            for name in os.listdir(src):
                try:
                    _move_no_overwrite(os.path.join(src, name),
                                       os.path.join(dst, name))
                except FileExistsError:
                    leftover = True      # 新位置已有 → 保留两者
                except OSError:
                    leftover = True      # 单项失败：留在源目录下次重试
            try:
                if not leftover and not os.listdir(src):
                    os.rmdir(src)        # 空目录才删得掉
            except OSError:
                pass
            return
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError:
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                     getattr(os, "O_BINARY", 0))
        try:
            with os.fdopen(fd, "wb") as out:
                with open(src, "rb") as inp:
                    shutil.copyfileobj(inp, out)
        except Exception:
            try:
                os.remove(dst)
            except OSError:
                pass
            raise
    try:
        os.remove(src)
    except OSError:
        pass


def _legacy_data_sources():
    """枚举所有可能藏着用户数据的旧位置（按可信度排序）。

    覆盖真实升级路径（内置升级会留下 `<app>.bak-<时间戳>/` 备份目录，
    其中的 `_internal/data` 才是旧版实际写入位置）：
      1. `<app>/_internal/data`        —— 本版之前的错位位置（升级后仍在）
      2. `<parent>/<app>.bak-*/_internal/data` —— 升级备份里的错位位置
      3. `<parent>/<app>.bak-*/data`           —— 升级备份里 bat 搬回的那层
      4. `<parent>/<app>.bak-*/` 下任意 `*_internal/data`（嵌套壳目录兜底）
    只返回「确实像用户数据」且不等于当前 DATA_DIR 的目录。
    """
    out = []
    cur = os.path.normpath(DATA_DIR)
    cands = []
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(BASE_DIR, "data"))          # <app>/_internal/data
        try:
            parent = os.path.dirname(APP_DIR)
            prefix = os.path.basename(APP_DIR) + ".bak-"
            for name in sorted(os.listdir(parent), reverse=True):   # 时间戳倒序：最新优先
                if not name.startswith(prefix) or name == prefix:
                    continue
                bak = os.path.join(parent, name)
                if not os.path.isdir(bak):
                    continue
                cands.append(os.path.join(bak, "data"))
                # 嵌套壳目录形态（zip 顶层带应用名壳）：<bak>/<app>/_internal/data
                try:
                    for sub in os.listdir(bak):
                        sp = os.path.join(bak, sub)
                        if os.path.isdir(sp):
                            cands.append(os.path.join(sp, "_internal", "data"))
                except Exception:
                    pass
                cands.append(os.path.join(bak, "_internal", "data"))
        except Exception:
            pass
    seen = set()
    for p in cands:
        try:
            p = os.path.normpath(p)
            if p in seen or p == cur:
                continue
            seen.add(p)
            if os.path.isdir(p) and _looks_like_user_data(p):
                out.append(p)
        except Exception:
            continue
    return out


def _merge_log_dir(legacy, final_logs):
    """把一个旧日志目录递归并入 data/logs（后台线程调用）。
    宁可留旧目录也不能丢文件：全部条目处理成功才删源。

    子目录直接建（只建目录不覆盖文件）——目标侧没有就跳过不建的话，空子
    目录永远算未合并，源目录永远删不掉，每次启动重扫同一批死目录；只要
    没有复制失败就删源。
    """
    import shutil
    merged_this = 0
    unmerged = []
    for root, dirs, files in os.walk(legacy):
        rel = os.path.relpath(root, legacy)
        droot = final_logs if rel == "." else os.path.join(final_logs, rel)
        os.makedirs(droot, exist_ok=True)
        for fn in files:
            s, d = os.path.join(root, fn), os.path.join(droot, fn)
            if os.path.exists(d):
                continue
            try:
                # 目标已存在时 copy2 会覆盖——外面已判 exists，但并发窗口
                # 仍可能顶掉；用独占创建保住「不覆盖」语义
                with open(s, "rb") as inp:
                    fd = os.open(d, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                                 getattr(os, "O_BINARY", 0))
                    with os.fdopen(fd, "wb") as out:
                        shutil.copyfileobj(inp, out)
                try:
                    shutil.copystat(s, d)
                except OSError:
                    pass
                merged_this += 1
            except FileExistsError:
                pass                    # 并发创建：以新位置为准
            except Exception:
                unmerged.append(fn)
        for dn in dirs:                 # 只建目录，绝不覆盖已有内容
            try:
                os.makedirs(os.path.join(droot, dn), exist_ok=True)
            except OSError:
                unmerged.append(dn + os.sep)
    if not unmerged:
        shutil.rmtree(legacy, ignore_errors=True)
    return merged_this, unmerged


def _migrate_legacy_user_data():
    """旧位置用户数据自动归位到数据目录（防「找不到了」，不阻塞启动）：
    - BASE_DIR/cmdlib.json → DATA_DIR/cmdlib.json
    - 旧日志（BASE_DIR/serial_logs/ 及其历史形态 ~/.serialconsole_pro/logs、
      旧数据目录 logs）→ 一律并入 DATA_DIR/logs（目录合一：只留一个 logs），
      并清掉 config.log_dir 让其走默认——日志库从此只认 data/logs。
    - `<app>/_internal/data`、升级备份 `<app>.bak-*/.../data` →
      `<app>/data`。打包版曾把默认数据目录算成 _internal/ 下（见 _app_dir
      注释），升级后旧凭据/session/命令库都留在那些位置；自动搬回来，
      否则用户看到「凭据没了、要重配」。
    归位原则：新位置已有同名不覆盖；全部搬入成功才删旧目录。
    隔离态（FC_STATE_DIR，测试/沙箱）下**整体不做**：它扫的 BASE_DIR/APP_DIR
    是真实的项目根，不认隔离开关——在那些目录真实存在的开发机上跑测试，
    会把真实的 cmdlib.json / serial_logs 搬进沙箱并删掉源。"""
    import shutil
    if os.environ.get("FC_STATE_DIR"):
        return
    try:
        # 先把错位的用户数据整体归位——必须排在 cmdlib/logs 归位之前
        # （那些逻辑把 BASE_DIR/data 当旧位置，顺序反了会对刚搬完的目录重复处理）
        # 归位目标是**实际生效的** DATA_DIR：用户若在设置里指定过数据目录，
        # 数据就该落那儿，不能硬塞进 app/data 造成两份。
        # 短路：DATA_DIR 已有用户数据 = 正常在用的机器，不必去翻历史目录
        #（.bak-*/ 里可能有几十万文件，listdir 有成本；也避免把旧机器的
        # 陈旧数据混进已正常的安装）
        #
        # **导入期只同步搬小凭据，大目录交给后台线程**：导入期整目录搬过
        # 797MB（nav/logs/webview_cache），界面无进度地卡住——启动不许有
        # 耗时操作。
        if getattr(sys, "frozen", False) and not _looks_like_user_data(DATA_DIR):
            target = DATA_DIR
            srcs = _legacy_data_sources()
            for src_dir in srcs:
                try:
                    os.makedirs(target, exist_ok=True)
                    _merge_small_first(src_dir, target)
                except Exception:
                    pass
            if srcs:
                def _bg_merge(srcs=srcs, target=target):
                    for src_dir in srcs:
                        try:
                            _merge_dir_into(src_dir, target)
                        except Exception:
                            pass
                try:
                    threading.Thread(target=_bg_merge, daemon=True,
                                     name="legacy-data-merge").start()
                except Exception:
                    pass
        # cmdlib.json
        legacy_cmd = os.path.join(BASE_DIR, "cmdlib.json")
        if os.path.isfile(legacy_cmd) and os.path.normpath(legacy_cmd) != os.path.normpath(CMD_LIB_FILE):
            if not os.path.exists(CMD_LIB_FILE):
                shutil.copy2(legacy_cmd, CMD_LIB_FILE)
            if os.path.exists(CMD_LIB_FILE):
                os.remove(legacy_cmd)
                # 命令库换了来源，通知一次（此刻钩子可能还没注册，
                # cred_mirror 的启动全量对齐会兜底）
                notify_user_file_written(os.path.basename(CMD_LIB_FILE))
        # 旧日志目录合并入 data/logs
        # 导入期只建目录 + 修正 config.log_dir（微秒级），实际复制交后台
        # 线程——同步 os.walk + copy2 在旧 serial_logs 有几百 MB 时卡启动
        #（用户红线：启动不许有耗时操作）。
        final_logs = os.path.join(DATA_DIR, "logs")
        os.makedirs(final_logs, exist_ok=True)
        legacy_log_dirs = [
            os.path.join(APP_DIR, "serial_logs"),                     # 旧版本工具目录
            os.path.join(BASE_DIR, "serial_logs"),                    # 旧版本工具目录（源码形态）
            os.path.join(BASE_DIR, "data", "serial_logs"),            # 上一版归位目标
            os.path.join(DATA_DIR, "serial_logs"),
        ]
        _pending = [p for p in legacy_log_dirs
                    if os.path.isdir(p) and
                    os.path.normpath(p) != os.path.normpath(final_logs)]
        if _pending:
            def _bg_merge_logs(dirs=_pending, dst=final_logs):
                import shutil as _sh
                for legacy in dirs:
                    try:
                        _merge_log_dir(legacy, dst)
                    except Exception:
                        pass
            try:
                threading.Thread(target=_bg_merge_logs, daemon=True,
                                 name="legacy-logs-merge").start()
            except Exception:
                pass
        # config.log_dir 指旧位置的 → 清掉走默认（data/logs）；指外部自定义的不动
        cfg = _load_config()
        old_ld = cfg.get("log_dir") or ""
        if old_ld and os.path.abspath(old_ld) != os.path.abspath(final_logs):
            # 指向的不是最终目录：若在已知旧位置集合内则清除（走默认合一）；
            # 指向完全外部目录的保留（用户特意自定义）
            known_old = {os.path.abspath(p) for p in legacy_log_dirs if os.path.isdir(p)}
            if os.path.abspath(old_ld) in known_old or os.path.abspath(old_ld).endswith("serial_logs"):
                cfg.pop("log_dir", None)
                _save_config(cfg)
                global LOG_DIR
                if not os.environ.get("SERIAL_LOG_DIR"):
                    LOG_DIR = final_logs
    except Exception:
        pass

_migrate_legacy_user_data()

# os.replace 撞上「刚写完就被安全软件扫描」时的等待上界（秒）。配置 / 状态
# 文件的 tmp 一写完就可能被扫上好几秒，固定的「6 次 × 20ms」等不到那一下。
REPLACE_WAIT = 8.0


def replace_retry(src, dst, tries=6, wait=0.02, budget=None, op=None):
    """os.replace 带重试。

    PermissionError（Windows 下目标正被读句柄 / 安全软件扫描短暂持有——默认
    open() 不带 FILE_SHARE_DELETE）时重试；其它 OSError（磁盘满、路径非法）不
    重试，直接抛给调用方如实报错。业务落盘绝不能因为一次占用就失败。

    budget：总等待上界（秒）。给了就按 wait 起步翻倍退避（封顶 0.5 秒），等到
    预算用尽才抛——配置 / 状态文件的写回用这个。不给是老行为（tries 次、每次
    等 wait）：worker 心跳这类高频小文件沿用，别让目标被长期占用时把线程拖住。
    op：换名用的操作，默认 os.replace；目录换位（目标不存在时的改名）传
    os.rename——目标已存在时它抛 FileExistsError，不在重试之列，正好。"""
    fn = os.replace if op is None else op
    last = None
    slept = 0.0
    delay = wait
    tries_left = tries
    while True:
        try:
            fn(src, dst)
            return
        except PermissionError as e:
            last = e
        if budget is None:
            tries_left -= 1
            if tries_left <= 0:
                break
            t = wait
        else:
            if slept + delay > budget:    # 再等就超预算：当真被占用，抛
                break
            t = delay
            delay = min(delay * 2, 0.5)
        time.sleep(t)
        slept += t
    raise last


# ---- 配置 ----
# config.json 多方共写，全部落盘经模块级 _CONFIG_LOCK 串行化 + 原子写
#（tmp+replace，唯一 tmp 名）+ 坏读 .bad 隔离——裸 "w" 直写一旦撕裂，各读方
# except 返回 {} 会让下一次任一保存把全量配置静默清零。
_CONFIG_LOCK = threading.Lock()
# 内存中最后一次成功读到的配置。读取侧 IO 故障时用它兜底——「读不到」
# 绝不能等价于「空的」，否则下一次任何字段级保存都会把整份配置写没。
_CFG_LAST = {"d": {}}

# 只有「内容真的坏了」才允许隔离（用户实锤 config 被洗成 2 个键）。
# 判据用 json.JSONDecodeError / UnicodeDecodeError；PermissionError、共享
# 冲突（WinError 32，另一个进程正持有）、杀软扫描占用等**读取侧 IO 故障
# 一律不算坏**——文件内容可能是完好的，改个名就永久把它踢出视线。
# 判据常量（_CONFIG_CORRUPT_EXC / _CONFIG_READ_TRIES）定义在 _selfheal_cfg
# 之前：导入期自愈要用，与这里同一口径。


def _cfg_read_strict():
    """读 config.json，区分「不存在 / 内容坏 / 暂时读不到」三种情况。

    返回 (data, state)：
      · ("ok", dict)        正常
      · ("missing", {})     文件不存在（首次启动）
      · ("corrupt", {})     内容确实坏了（解析失败）——只有这种才隔离
      · ("io_error", None)  暂时读不到（占用/权限/IO 故障）——调用方**不得**
                            把它当空配置写回，否则就是全量清空
    """
    data = None
    state = "ok"
    for i in range(_CONFIG_READ_TRIES):
        try:
            # utf-8-sig：本仓库编辑链会产出带 BOM 的文件，裸 utf-8 会让带 BOM
            # 的合法 config 在这里解析失败、被判「损坏」隔离掉。
            # _selfheal_cfg 同口径。
            with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            state = "ok"
            break
        except FileNotFoundError:
            return None, "missing"
        except _CONFIG_CORRUPT_EXC:
            state = "corrupt"
            data = None
            break                      # 内容坏：重试没有意义
        except OSError:
            # 占用/权限/瞬时 IO：等一会儿再试，绝不在这里下结论
            state = "io_error"
            if i < _CONFIG_READ_TRIES - 1:
                time.sleep(0.05 * (i + 1))
    if state == "io_error":
        return None, "io_error"
    if not isinstance(data, dict):
        return None, "corrupt"
    return data, state


def cfg_read():
    """读 config.json。不存在 → {}；内容坏（JSON 解析失败）→ 隔离 .bad 后
    返回 {}；**暂时读不到 → 返回内存中最后一次成功读到的那份**（没有就用
    {}），绝不改名、绝不假装是空配置。

    隔离判据只认解析失败：把读取侧 IO 故障当损坏会拿 {} 落盘，任一写入点
    `_save_config({**_load_config(), ...})` 一执行就是全量清空（用户实锤
    39 键被抹成 2 键）。
    """
    data, state = _cfg_read_strict()
    if state == "ok":
        _CFG_LAST["d"] = data
        return data
    if state == "missing":
        return {}
    if state == "io_error":
        # 读不到 ≠ 空。返回上次成功读到的内容（初始为空，但至少不会主动清盘）
        import src.core.backend_log as _bl
        try:
            _bl.warn("config", "读取 config.json 暂时失败（占用/权限），"
                               "本次按上次成功读取的内容处理")
        except Exception:
            pass
        return dict(_CFG_LAST["d"] or {})
    # state == "corrupt"：内容确实解析不了，隔离留档（坏件多半是刚被外部程序写坏的，
    # 可能正被扫描——带上界等，隔离不出去的话后面的恢复就落不到原位）
    try:
        replace_retry(CONFIG_FILE, CONFIG_FILE + ".bad", budget=REPLACE_WAIT)
    except OSError:
        pass
    try:
        import src.core.backend_log as _bl
        _bl.error("config", "config.json 内容损坏（JSON 解析失败），已隔离为 "
                            "config.json.bad")
    except Exception:
        pass
    return {}

def cfg_commit(mutator):
    """原子读-改-写 config.json（锁内整事务）。mutator(d) 就地修改 d。
    返回 (ok, err)。读方语义：锁外热路径读不加锁（GIL 下瞬时陈旧可容忍），
    关键在坏文件已被 cfg_read 隔离、写方全部串行。
    替换成功后把**上一版**内容留底到 config.json.bak（滚动一份）——
    误操作（清空 recent/roots 的端点被意外触发）与半写损坏后可手工恢复。
    上一版的字节在替换前从盘上读（本次写失败不动 .bak）。"""
    import time as _time
    with _CONFIG_LOCK:
        # 写前必须确认「读到的是真实内容」——暂时读不到（占用/权限）
        # 时不做任何写入，直接失败返回。否则以空 dict 为基线落盘 = 全量清空。
        d, _st = _cfg_read_strict()
        if _st == "io_error":
            return False, "config.json 暂时不可读（占用/权限），本次未写入"
        if _st == "corrupt":
            # 运行期撞上坏文件（导入期自愈之后文件又坏了：外部编辑写坏、
            # 磁盘错误）。走与导入期同一套自愈：坏件留证 → 从 .bak / 镜像
            # 恢复并落盘 → 以恢复出来的配置为基线继续本次写入（以空 dict
            # 为基线会把全部设置洗成只剩本次改的键，且坏件没有留证）。
            d = _selfheal_cfg()
        elif not isinstance(d, dict):
            d = {}
        # 护栏基线 = 磁盘上刚读到的内容（不是内存缓存）：要防的是「这一次
        # 写入把盘上已有的配置写没」，拿盘上的现状比才对得上语义。
        _before = dict(d)
        try:
            r = mutator(d)
            if isinstance(r, dict):
                d = r
            # 护栏：新配置比旧配置少了大量键 → 极可能是灾变（读失败/逻辑
            # bug 把内存配置洗空了），拒绝落盘并留现场（用户实锤场景：39 键
            # 被写成 2 键）。只有**旧配置本身就健壮**才拦——空白配置起步、
            # 或本来就是小配置（测试夹具/新用户）时删几个键是正常操作，
            # 不能误伤。下限：旧配置 ≥ 8 键，且丢失 ≥ 5 键、≥ 40%。
            if _st == "ok" and isinstance(d, dict):
                old = _before
                if len(old) >= 8:
                    lost = len(set(old) - set(d))
                    if lost >= 5 and lost * 10 >= len(old) * 4:
                        try:
                            import src.core.backend_log as _bl
                            _bl.error(
                                "config", "拒绝写入：新配置比现有少 %d 个键"
                                          "（%d → %d），疑似内存配置被清空。"
                                          "现场：config.json.reject-%d"
                                          % (lost, len(old), len(d), int(_time.time())))
                        except Exception:
                            pass
                        try:
                            import shutil as _sh
                            _sh.copy2(CONFIG_FILE, CONFIG_FILE + ".reject-%d"
                                      % int(_time.time()))
                        except Exception:
                            pass
                        return False, "配置骤减 %d 键，拒绝写入" % lost
            # config 在数据目录里（不在锚点）——目录导入期已建，不再动 HOME_DIR
            _prev = None
            try:
                with open(CONFIG_FILE, "rb") as f:
                    _prev = f.read()   # 上一版字节（替换前留底）
            except OSError:
                _prev = None
            # 留底不能被坏件污染：主文件此刻若是坏的（本次从损坏态恢复/
            # 新建），读到的「上一版」就是坏件——原样写进 .bak 会把里面那份
            # 好副本盖掉，下次自愈就没得用了。解析不了就不覆盖，保住已有的
            # .bak。
            if _prev is not None and not _cfg_bytes_ok(_prev):
                _prev = None
            tmp = "%s.tmp.%d.%d" % (CONFIG_FILE, os.getpid(), threading.get_ident())
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
            # 目标被读句柄 / 安全软件扫描短暂持有时等它放开（见 replace_retry）
            replace_retry(tmp, CONFIG_FILE, budget=REPLACE_WAIT)
            if _prev:
                try:
                    with open(CONFIG_FILE + ".bak", "wb") as f:
                        f.write(_prev)
                except OSError:
                    pass
            if isinstance(d, dict):
                _CFG_LAST["d"] = d
            # 通知 cred_mirror 把 config 镜像进 data_backup\——config 必须在
            # 任何备份里，漏了它备份就救不了 config
            try:
                notify_user_file_written("config.json")
            except Exception:
                pass
            return True, None
        except Exception as e:
            return False, str(e)

def _load_config():
    """读取持久化配置（数据目录里的 config.json：数据目录/日志目录/主题/最近记录）。"""
    return cfg_read()

def _save_config(cfg):
    """保存配置到 工具目录/data/config.json（不随数据目录走）。整量替换语义；
    锁内原子写（裸 "w" 直写是撕裂的头号来源）。"""
    def _whole(d):
        d.clear()
        d.update(cfg)
    cfg_commit(_whole)

# 优先级：环境变量 > 配置文件 > 默认值
_cfg = _load_config()


def _resolve_log_dir(cfg):
    """日志目录：环境变量 > config 的 log_dir > 数据目录\\logs。config 的 log_dir 落在启动时
    被拒收的数据目录里面时不认（迁移本来就把 log_dir 设成 <数据目录>\\logs）——数据目录都
    不认了，日志没有还往那儿写的道理。别处自定义的照旧用。"""
    from_env = os.environ.get("SERIAL_LOG_DIR")
    if from_env:
        return from_env
    ld = cfg.get("log_dir")
    rejected = DATA_DIR_REJECTED["dir"] if DATA_DIR_REJECTED else ""
    if rejected and isinstance(ld, str) and ld.strip() \
            and (same_real_dir(rejected, ld) or path_is_ancestor(rejected, ld)):
        return DEFAULT_LOG_DIR
    return ld or DEFAULT_LOG_DIR


LOG_DIR = _resolve_log_dir(_cfg)
COMMON_BAUDS = [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600]

# ---- 命令库持久化 ----
def _load_cmd_lib():
    """读取持久化命令库 [{name, cmd}]。"""
    try:
        with open(CMD_LIB_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        # 兼容旧格式：字符串数组 → [{name:'', cmd:旧值}]
        return [c if isinstance(c, dict) else {"name": "", "cmd": c} for c in data]
    except Exception:
        return []

CMD_LIB_BAK = CMD_LIB_FILE + ".bak"      # 上一版（每次写前滚动留底）
CMD_LIB_SNAP_DIR = CMD_LIB_FILE + ".snap"  # 最近 N 份带时间戳快照
CMD_LIB_SNAP_KEEP = 5


def _rotate_cmd_lib_backup():
    """写前把当前 cmdlib.json 留底（真实事故：命令库被清成一条
    `{"name":"a","cmd":"echo 1"}`，全盘无任何副本可恢复）。它是用户手写的
    资产，比 config 更难重建。两层留底：
      · cmdlib.json.bak        上一版（覆盖即可，手工恢复首选）
      · cmdlib.json.snap/      最近 N 份带时间戳（防「连续两次异常写」把
                               .bak 也洗掉——真实事故里前端正是连续提交）
    """
    try:
        if not os.path.isfile(CMD_LIB_FILE):
            return
        import shutil
        import time as _t
        # 1) 滚动 .bak
        try:
            shutil.copy2(CMD_LIB_FILE, CMD_LIB_BAK)
        except OSError:
            pass
        # 2) 时间戳快照（同一秒内多次写只留最新一份，防抖）
        os.makedirs(CMD_LIB_SNAP_DIR, exist_ok=True)
        stamp = _t.strftime("%Y%m%d-%H%M%S", _t.localtime())
        snap = os.path.join(CMD_LIB_SNAP_DIR, "cmdlib-%s.json" % stamp)
        if not os.path.exists(snap):
            shutil.copy2(CMD_LIB_FILE, snap)
        snaps = sorted(os.listdir(CMD_LIB_SNAP_DIR))
        for old in snaps[:-CMD_LIB_SNAP_KEEP]:
            try:
                os.remove(os.path.join(CMD_LIB_SNAP_DIR, old))
            except OSError:
                pass
    except Exception:
        pass        # 留底失败绝不能挡住正常保存


def _save_cmd_lib(lib):
    """保存命令库到工具目录 cmdlib.json。（用户铁律：外部不得改命令库，仅工具 UI 写）
    原子写——裸 "w" 直写期间镜像线程可能读到半截 JSON。
    写前滚动留底（见 _rotate_cmd_lib_backup）。"""
    tmp = None
    try:
        txt = json.dumps(lib, ensure_ascii=False, indent=2)
        tmp = "%s.%d.%d.tmp" % (CMD_LIB_FILE, os.getpid(),
                                threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(txt)
        _rotate_cmd_lib_backup()
        replace_retry(tmp, CMD_LIB_FILE)
        tmp = None
        notify_user_file_written(os.path.basename(CMD_LIB_FILE))
        return True
    except Exception:
        if tmp:
            try:
                os.remove(tmp)
            except Exception:
                pass
        # 保存失败必须留一条错误日志（别的落盘点至少 log.warning）——
        # 不记的话，重试耗尽后用户的命令库改动就无声蒸发。
        try:
            import logging
            logging.getLogger("app_state").error(
                "命令库保存失败（改动未落盘）：%s", CMD_LIB_FILE,
                exc_info=True)
        except Exception:
            pass
        return False

# ---- 全局单调递增序列号 ----
# 作为分页/搜索的稳定游标（避免 ms 时间戳同值）
_SEQ_COUNTER = itertools.count(1)
_SEQ_LOCK = threading.Lock()

def _next_seq():
    with _SEQ_LOCK:
        return next(_SEQ_COUNTER)

# ---- 连接表（port_id -> SerialPort/SSHConnection）----
_ports = {}
_ports_lock = threading.Lock()

# ---- AI 接入层状态 ----
# AI 订阅：跨所有串口的全局流，AI 可实时获取所有串口数据
_ai_clients = []       # AI SSE Queue 列表
_ai_clients_lock = threading.Lock()

# 前端已打开的日志文件列表（前端上报，供 MCP/AI 查询"用户当前在看哪个日志"）
# 每项: {"name": 显示名, "path": 绝对路径或日志目录内文件名, "port_id": 前端 tab id, "total": 行数}
_open_logs = []
_open_logs_lock = threading.Lock()

# MCP 最近调用记录（mcp_server.py 通过 /api/ai/mcp_report 上报，前端状态面板展示）
# 每项: {"ts": 时间戳, "tool": 工具名, "args摘要": 参数摘要, "ok": 是否成功}
_mcp_calls = []
_mcp_calls_lock = threading.Lock()
_MCP_CALLS_MAX = 50

# ---- 日志索引缓存 ----
from src.core.log_index import LogIndex
_log_index_cache = {}  # path -> LogIndex
_log_index_lock = threading.Lock()

def _get_log_index(path):
    """获取/缓存日志索引。每次调用都触发 build()——内部按 _built_size
    判断文件是否追加，未变则 O(1) 返回，追加则增量续扫。"""
    with _log_index_lock:
        if path not in _log_index_cache:
            _log_index_cache[path] = LogIndex(path)
        idx = _log_index_cache[path]
        idx.build()
        return idx

def _broadcast_to_ai(item):
    """串口有新行时，同时推给所有 AI 订阅者。
    队列满时丢最旧腾位，不移除客户端（避免误杀仍在消费的订阅者）。"""
    with _ai_clients_lock:
        for q in _ai_clients:
            try:
                q.put_nowait(item)
            except Exception:
                try:
                    q.get_nowait()
                    q.put_nowait(item)
                except Exception:
                    pass


# ---- Windows 保留设备名防线：CON/COM1 等设备名传给 open() 会永久阻塞
# worker 线程——flask threaded 下 30 并发即泄漏 30 线程不可回收 ----
_WIN_RESERVED = ({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
                 | {"COM%d" % i for i in range(1, 10)}
                 | {"LPT%d" % i for i in range(1, 10)})


def reject_win_devpath(path):
    """路径含 NUL 或 basename 命中 Windows 保留设备名 → True（调用方 400 拒）。
    CON.txt 这类「带扩展名的设备名」同样会打开设备，按去扩展名判定。"""
    try:
        s = str(path)
    except Exception:
        return True
    if not s:
        return False   # 空路径=缺参语义，交调用方原校验
    if "\x00" in s:
        return True
    base = os.path.basename(s.rstrip(chr(92) + "/"))   # \ 与 /（避免源码转义歧义）
    # Windows 剥组件尾空白后与设备名比对——实测 "CON .txt" 家族 open() 会
    # 打开设备（内容写入控制台、read() 永久阻塞）。首段必须再 rstrip 点空格：
    # 「点前空格=合法文件名」不成立，剥完的全是设备路径。整名预剥保留（无害）。
    b = base.rstrip(". ")
    stem = b.split(".")[0].rstrip(". ") if "." in b else b
    return stem.upper() in _WIN_RESERVED


def export_target_err(path):
    """导出类接口的「用户自选保存路径」校验。返回 None=通过，否则错误文案。

    前端先经 Electron 壳的保存框（fc:save-as）拿到路径、再回传后端落盘——
    后端因此多了一个「按调用方给的路径写文件」的入口，必须收口。

    只拦一件事：**覆盖工具自身的文件**。已存在的目标若落在 config 的家、
    数据目录、锚点之内 → 拒绝（config / 凭据 / 命令库 / 日志 / endpoint
    都在这些目录里，导出内容一写就把它们盖掉）。新建文件放哪都行；这些
    目录之外已有的文件，由用户在保存框里自己确认覆盖。"""
    try:
        if not isinstance(path, str) or not path.strip():
            return "路径无效"
        p = path.strip()
        if not os.path.isabs(p):
            return "保存路径必须是绝对路径"
        # 以 \\ 开头的一律拒：UNC 网络共享之外，也包括 \\?\ 与 \\.\ 设备命名
        # 路径（ntpath.splitdrive 对它们同样返回 \\ 开头的 drive）——与
        # _migrate_target_err「设备命名空间一律拒」同口径，属保守方向；
        # Electron 保存框不会返回这种形态，实际拦不到正常使用。
        if p.startswith("\\\\") or os.path.splitdrive(p)[0].startswith("\\\\"):
            return "不支持网络路径（UNC）或设备命名空间路径作为保存位置"
        if reject_win_devpath(p):
            return "路径含 Windows 保留设备名"
        if not os.path.exists(p):
            return None
        np_ = os.path.normcase(os.path.abspath(p))
        for home in (TOOL_DATA_DIR, DATA_DIR, HOME_DIR):   # 运行时取值：迁移后 DATA_DIR 会变
            h = os.path.normcase(os.path.abspath(home))
            if np_ == h or np_.startswith(h.rstrip("\\/") + os.sep):
                return "不能覆盖工具自身的数据或配置文件——请另选保存位置"
    except Exception:
        return "保存路径校验失败"
    return None
