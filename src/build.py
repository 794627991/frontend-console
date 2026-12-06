# -*- coding: utf-8 -*-
"""PyInstaller 打包脚本：前端控制台 → onedir 应用目录（v2.3.0 起）。
源码整理后入口在 src/main.py，资源（web/、ico、vendor、spec）在项目根。
产物 = dist/前端控制台/（exe + _internal/ 依赖），供 electron-builder 打成安装包。

安装包是唯一发布物（2026-12-01 用户令：升级 zip 已退役，发布与在线升级都走安装包）。
发行版由环境变量 FC_EDITION 选（tools/editions.py 是唯一声明；不设 = 内部版，打包.bat
选 3 = 对外发布版本 public：裁掉纯内网功能，输出到 dist/前端控制台_public，不出资源包、
不进 releases）。用法：
  build.py             正式打包的第 1 步：后端正包 + 离线资源包（打包.bat 调）
  build.py --offline   只做离线资源包
  build.py --publish   打包.bat 的第 3 步：把 electron-builder 出的安装包发布到
                       dist/releases/（清单 + 说明），供同事端在线升级"""
import os, re, sys, subprocess, shutil

# v3.4.96：输出编码兜底——打包窗口的代码页是 936、打包_debug.bat 还设了
# PYTHONIOENCODING=gbk，⚠/✓ 等字符在重定向（>file / CI）下 gbk 不可编码直接
# UnicodeEncodeError 崩掉
# 尾段（实测崩在 _publish 最后一行 ⚠ 提示；交互式控制台无恙故此前未现）。
# replace：坏字符落 ? 不致命
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except Exception:
        pass

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 项目根
if BASE not in sys.path:
    sys.path.insert(0, BASE)   # v2.3.1：tools.encrypt_pkg 在项目根下（py src/build.py 时 path[0]=src/）
from tools import editions   # noqa: E402  发行版声明：裁哪些域、对外版守卫查什么
APP_NAME = "前端控制台"
# v3.5.248（打包_debug.bat）：HG_NO_ENCRYPT=1 = 调试包——独立目录、源码明文；
# 不发布、不出离线资源包（调试包不进 releases 分发流），由 打包.bat 选 2 自己出安装包
DEBUG = os.environ.get("HG_NO_ENCRYPT") == "1"
MAIN = os.path.join(BASE, "src", "main.py")
ICON = os.path.join(BASE, "ico", "app.ico")

def _test_identity():
    """打包脚本自己的闸门（2026-11-30 用户令 D29）：测试身份下不自动制作任何东西。"""
    return bool(os.environ.get("FC_TEST_CHILD") or os.environ.get("FC_STATE_DIR"))


def _ensure_docenv_for_packaging():
    """打包前把文档运行时备好（2026-11-30 用户令 D29：调试机是一切资源的源头，
    不允许「要手动跑脚本」）。安装包里的文档运行时就是工程里的 docenv/——原先
    打包前什么都不查，工程里没有它时照样打出不带它的正式安装包。

    直接跑 tools/build_docenv.py（不带参数）：它自己会判断——没做过、制作输入变了
    （依赖清单、制作方式版本号）、或者做过但自检不过，就做一遍；都没变且自检通过
    就跳过。做完还不行就停——不出残缺的包。调试包同样走这里：它是安装包形态，
    装它的机器同样不该缺。测试身份下只跳过，不制作。

    不先跑 --check 再决定（2026-12-01 评审更正）：--check 只跑探针、不比对制作输入，
    过期但还能跑的旧运行时会被它放行——比如入口改名之前做的那份，随后被下面的发布
    守卫拦下，提示「请重跑 tools/build_docenv.py」，正是 D29 要消灭的那种提示。

    环境变量按镜像档位传（2026-12-01 用户令「一定优先国内镜像」）：与设置页的
    「制作」同一份（res_install.docenv_build_env）。原先这里什么都不传——脚本
    单独运行时官方在前、内置镜像兜底，pip 与 npm 用它们自己的默认配置，嵌入式
    Python、qpdf、pip、npm 四个下载都没优先国内镜像（三项的 fetch_doc_tools.py
    一直是按档位取候选的，只有这条路径漏了）。

    测试身份跳过时要说出来（2026-12-01 对抗审）：用户自己的终端里若残留着
    FC_STATE_DIR / FC_TEST_CHILD，静默跳过之后下面的发布守卫只查 docenv 在不在，
    过期的运行时就原样打进包里。"""
    if _test_identity():
        print("[文档运行时] 检测到测试身份（设了 FC_TEST_CHILD 或 FC_STATE_DIR）：跳过打包前的"
              "自动备齐。如果你是在自己的终端里正式打包，请先清掉这两个环境变量再打包——"
              "否则过期的文档运行时会原样进包。")
        return
    script = os.path.join(BASE, "tools", "build_docenv.py")
    if not os.path.isfile(script):
        raise SystemExit("[发布守卫] 找不到 tools/build_docenv.py，确认不了文档运行时，"
                         "禁止发布")
    from src.res.res_install import docenv_build_env   # 惰性导入：测试身份下到不了这里
    rc = subprocess.run([sys.executable, script], cwd=BASE,
                        env=docenv_build_env()).returncode
    if rc == 0:
        return
    if rc == 3:
        # 重做完了自检仍不过：脚本已经把话说到安全软件上了，这里只负责停下
        raise SystemExit("[发布守卫] 文档运行时重做之后自检仍不过（退出码 3）——多半是"
                         "安全软件在隔离刚落位的文件，见上面的提示；排除之后重跑，禁止发布")
    raise SystemExit("[发布守卫] 文档运行时没能自动备好（退出码 %s）——原因见上面的"
                     "输出；联网后重跑即可，禁止发布" % rc)


def _ensure_doc_tools_cached(kinds):
    """要打进离线资源包的文档工具三项，offline_assets/ 里没解好的自动补（D29）。
    kinds 为 None 或空 = 全量。只补这次要打的。"""
    if _test_identity():
        return
    want = [k for k in ("pandoc", "poppler", "libreoffice")
            if not kinds or k in kinds]
    if not want:
        return
    script = os.path.join(BASE, "tools", "fetch_doc_tools.py")
    if not os.path.isfile(script):
        raise SystemExit("[发布守卫] 找不到 tools/fetch_doc_tools.py，确认不了文档工具，"
                         "禁止发布")
    miss = [k for k in want
            if subprocess.run([sys.executable, script, "--check", k], cwd=BASE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                              ).returncode != 0]
    if not miss:
        return
    print("[文档工具] offline_assets/ 里还没有 %s，自动下载并解好"
          "（共约 0.4 GB，解出来约 2 GB，LibreOffice 要几分钟）…" % "、".join(miss))
    rc = subprocess.run([sys.executable, script] + miss, cwd=BASE).returncode
    if rc != 0:
        raise SystemExit("[发布守卫] 文档工具没能自动准备好（退出码 %s）——原因见上面的"
                         "输出；联网后重跑即可，禁止发布" % rc)


def _ensure_bundled_runtime():
    """打包前把随安装包自带的运行时（Node.js / npm）备好（2026-12-05 用户令「安装包里
    自带 npm」）。跑 tools/fetch_runtime.py：已经好且版本与依赖清单一致就跳过；没好就
    下载（国内镜像在前、官方兜底）、核对官方校验值、解到工程根 runtime\\node\\。
    做完还不行就停——不出一个首启连 Node 都没有的包。测试身份下只跳过，不下载。"""
    if _test_identity():
        print("[Node 运行时] 检测到测试身份（设了 FC_TEST_CHILD 或 FC_STATE_DIR）：跳过打包前的"
              "自动备齐。自己的终端里正式打包请先清掉这两个环境变量")
        return
    script = os.path.join(BASE, "tools", "fetch_runtime.py")
    if not os.path.isfile(script):
        raise SystemExit("[发布守卫] 找不到 tools/fetch_runtime.py，确认不了随安装包自带的 "
                         "Node 运行时，禁止发布")
    rc = subprocess.run([sys.executable, script], cwd=BASE).returncode
    if rc != 0:
        raise SystemExit("[发布守卫] 随安装包自带的 Node 运行时没能自动备好（退出码 %s）——"
                         "原因见上面的输出；联网后重跑即可，禁止发布" % rc)


def _check_bundled_runtime(app_dir):
    """发布守卫：随安装包自带的运行时在包里、完整、版本与依赖清单一致，而且没被
    PyInstaller 平铺到 _internal\\ 顶层（平铺的后果见 spec 里 docenv 那段注释）。"""
    from src.res import catalog
    _int = os.path.join(app_dir, "_internal")
    node_dir = os.path.join(_int, "runtime", "node")
    need = [os.path.join(node_dir, "node.exe"), os.path.join(node_dir, "npm.cmd")]
    miss = [os.path.relpath(p, _int) for p in need if not os.path.isfile(p)]
    if miss:
        raise SystemExit("[发布守卫] 包里没有随安装包自带的 Node 运行时（缺 %s）——上面的"
                         "自动备好没有成功，原因见输出；联网后重跑即可，禁止发布" % "、".join(miss))
    leak = [n for n in ("node.exe", "npm.cmd", "npm", "npx") if os.path.exists(os.path.join(_int, n))]
    if leak:
        raise SystemExit("[发布守卫] Node 运行时的文件被平铺到了 _internal\\ 顶层：%s ——"
                         "spec 里 runtime 不能放进 Analysis(datas=…)，禁止发布" % "、".join(leak))
    want = "v" + catalog.get("node")["version"]
    try:
        out = subprocess.run([need[0], "--version"], capture_output=True, text=True,
                             timeout=60).stdout.strip()
    except Exception as e:
        raise SystemExit("[发布守卫] 包里的 node.exe 跑不起来（%r），禁止发布" % e)
    if out != want:
        raise SystemExit("[发布守卫] 包里的 Node 是 %s，依赖清单登记的是 %s ——重跑打包让它"
                         "自动换成清单里的版本，禁止发布" % (out or "(没有输出)", want))
    print("[发布守卫] 随包的 Node 运行时在场（%s）" % out)


def build():
    # 文档运行时随安装包自带，包里必须有（D29）：缺了或过期就在这里自动备好
    _ensure_docenv_for_packaging()
    # 随包的 Node.js / npm 同理（2026-12-05 用户令「安装包里自带 npm」）
    _ensure_bundled_runtime()
    # 发行版（tools/editions.py）：不设 FC_EDITION = 内部版；打包.bat 选 3 设 public。
    # 拼错的值在这里就停——静默当成内部版，打出来的「对外版」就带着内网功能。
    # （test_doc_probes 钉着上一句必须是 build() 的第一件事，所以排在它后面）
    try:
        _ed = editions.current()
    except ValueError as e:
        raise SystemExit("[发布守卫] %s" % e)
    public = _ed == "public"
    if public and DEBUG:
        raise SystemExit("[发布守卫] 对外发布版本只有正式包形态（打包.bat 选 3），"
                         "不能与调试包开关 HG_NO_ENCRYPT=1 同用")
    # 离线资源包里的文档工具三项同理（D29）。2026-12-03 用户实锤「打完了，资源包
    # 还是这么小」：本函数下方直接 _build_offline_fcpk() 打全量包，而自动备齐原先
    # 只接在 `build.py --offline` 那条路（offline_main）——打包.bat 出的「全量包」
    # 因此没有 pandoc / poppler / libreoffice，输出里还一字不提。放在 PyInstaller
    # 之前：缺了就地停，不白跑几分钟的后端打包。对外发布版本不出资源包，不用备
    if not public:
        _ensure_doc_tools_cached(None)
    # 对抗审 P1-2：密钥必须在 encrypt_pkg（cython 收编 src/*.py）之前就绪
    # ——否则首发包的 exe 里没有密钥模块，用户机读不了同批产出的 .fcpk
    _ensure_fcpk_key()
    _sync_electron_version()
    if not os.path.exists(ICON):
        print("图标不存在，跳过图标")
        icon_arg = []
    else:
        icon_arg = ["--icon", ICON]

    # 用 spec 文件打包（spec 里配置了 excludes 排除 cryptography 等重依赖以加速启动）
    spec = os.path.join(BASE, APP_NAME + ".spec")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm"]
    # v3.5.248：调试包独立目录 dist/前端控制台_debug/——与正包互不覆盖；对外发布
    # 版本同理 dist/前端控制台_public/（三种包各在各的目录）
    _suffix = "_debug" if DEBUG else ("_public" if public else "")
    if _suffix:
        cmd += ["--distpath", os.path.join("dist", APP_NAME + _suffix)]
    cmd.append(spec)

    print("打包命令:", " ".join(cmd))
    subprocess.check_call(cmd, cwd=BASE)

    # v2.3.0 onedir：产物是应用目录（exe + _internal），exe 在目录内
    app_dir = os.path.join(BASE, "dist", APP_NAME + _suffix)
    # v3.5.248b（用户实锤 debug 打包「未找到 exe」）：PyInstaller onedir 产物
    # 恒在 distpath 下再套一层 name 目录（distpath\name\name.exe）
    # distpath 是 dist/前端控制台_debug，真身在其下 前端控制台/ 内
    if _suffix:
        app_dir = os.path.join(app_dir, APP_NAME)
    dist = os.path.join(app_dir, APP_NAME + ".exe")
    if os.path.exists(dist):
        # 发布守卫：
        # 1) web 明文目录必须在场（Flask 磁盘 serve 的唯一 UI 源）
        # 2) 已退役依赖反向校验——pywebview/pythonnet/clr_loader 一个都不许
        #    混进来（换壳 P4 后后端零 .NET 依赖，混入说明 spec/import 链回归）
        _need = [os.path.join(app_dir, "_internal", "web", "index.html")]
        for g in _need:
            if not os.path.exists(g):
                raise SystemExit("[发布守卫] 关键内容缺失：%s ——禁止发布，"
                                 "请检查 skip_top/打包配置后重打" % g)
        for _bad in ("webview", "pythonnet", "clr_loader"):
            _p = os.path.join(app_dir, "_internal", _bad)
            if os.path.exists(_p):
                raise SystemExit("[发布守卫] 已退役依赖被打进包：%s ——"
                                 "检查 spec hiddenimports / 遗留 import" % _p)
        # 3) 文档运行时（2026-11-30 自审 G-0）：docenv 里的 exe / pyd / dll 若被
        #    PyInstaller 当成二进制做依赖分析，python312.dll 与各 DLL 会被平铺到
        #    _internal\ 顶层，和主程序自己的运行库（3.14）相撞。spec 现在是分析完
        #    再追加，这里反向校验：顶层不许出现 docenv 的东西
        _int = os.path.join(app_dir, "_internal")
        _has_src = os.path.isdir(os.path.join(BASE, "docenv"))
        _has_pkg = os.path.isdir(os.path.join(_int, "docenv"))
        # 文档运行时随安装包自带（D07、D08），包里必须有（2026-11-30 用户令 D29）。
        # 原先只比较「工程里有没有」和「包里有没有」是否一致——两边都没有就放行，
        # 打得出一个不带文档运行时的正式安装包，同事装上后红条提示「安装包不完整，
        # 请重新安装」，重装多少次都一样。build() 开头已经自动备好它，这里到不了
        # 「工程里没有」那一步；真到了就是制作失败，不放行
        if not _has_src:
            raise SystemExit("[发布守卫] 工程里没有 docenv（文档运行时）——上面的自动"
                             "制作没有成功，原因见输出；联网后重跑即可，禁止发布")
        if not _has_pkg:
            raise SystemExit("[发布守卫] 工程里有 docenv，包里却没有 ——检查 spec 的 "
                             "SPECPATH 判断，禁止发布")
        _leak = [n for n in ("python312.dll", "python312.zip", "python312._pth", "fc-python.exe")
                 if os.path.exists(os.path.join(_int, n))]
        if _leak:
            raise SystemExit("[发布守卫] docenv 的文件被平铺到了 _internal\\ 顶层：%s ——"
                             "spec 里 docenv 不能放进 Analysis(datas=…)，禁止发布" % "、".join(_leak))
        if _has_pkg and not os.path.isfile(os.path.join(_int, "docenv", "python", "fc-python.exe")):
            raise SystemExit("[发布守卫] 包里的 docenv 不完整（缺 python\\fc-python.exe），禁止发布")
        # 运行时入口只能有 fc-python（2026-11-30 用户裁定）：docenv\python 排在 PATH
        # 最前，里面只要还有 python.exe / python3.exe，裸 python 就会被嵌入式解释器
        # 劫持（没有 pip、不读 PYTHONPATH）。早先的制作脚本复制过 python3.exe；更早
        # 的版本连 python.exe 本体都留着。包里还有它们，说明 docenv 是旧脚本做的
        for _n in ("python.exe", "python3.exe", "pythonw.exe"):
            if os.path.exists(os.path.join(_int, "docenv", "python", _n)):
                raise SystemExit("[发布守卫] 包里的 docenv 带 %s（旧版制作脚本的产物），"
                                 "会劫持裸 python ——请重跑 tools/build_docenv.py 后重新打包，"
                                 "禁止发布" % _n)
        # 4) 随安装包自带的运行时（Node.js / npm）：在、完整、版本对、没被平铺
        _check_bundled_runtime(app_dir)
        print("[发布守卫] web 在场；webview/pythonnet/clr_loader 均未混入")
        sz = sum(os.path.getsize(os.path.join(r, f))
                 for r, _, fs in os.walk(app_dir) for f in fs) / 1024 / 1024
        print(f"\n打包成功: {app_dir} ({sz:.1f} MB)")
        # 对外发布版本：spec 把 web/、ico/ 整目录收了进来，裁掉的功能域目录与随域
        # 文件在这里清掉（后端 src/<域> 不经 PyInstaller，摆 pyd 时就不拷）
        if public:
            _trim_edition_paths(app_dir)
        # v3.5.248（打包_debug.bat）：HG_NO_ENCRYPT=1 = 调试包——web 源码明文
        # （可直接查看/改），zip 照打（v3.5.248 用户定调「打包压缩还是要的」）
        # 但放 dist 根、不进 releases——升级分发流绝不收录调试包
        if DEBUG:
            # v3.5.267（全审）：debug 哨兵文件——selftest 据此区分 debug 明文
            # 形态与「正包加密失败态」（后者无 .fcenc 也无 .fcdebug，应 FAIL）
            try:
                open(os.path.join(app_dir, "_internal", ".fcdebug"), "w").close()
            except OSError:
                pass
            # v3.5.250（用户实锤 debug 包启动 ModuleNotFoundError: src.version）：
            # spec excludes 'src'——正包的 src 由 encrypt_pkg 编译成原生 pyd
            # 外置 _internal/src/（防反解），debug 跳过加密=没人生成 pyd=src
            # 整包缺失。debug 改为把 src 源树 .py 明文落 _internal/src/
            #（FrozenImporter 排除 src 后自动回落文件系统 import——这正是
            # 「不加密源码」的形态本体）
            _src_root = os.path.join(BASE, "src")
            _dst = os.path.join(app_dir, "_internal", "src")
            _n = 0
            for r, ds, fs in os.walk(_src_root):
                ds[:] = [d for d in ds if d != "__pycache__"]
                for f in fs:
                    if not f.endswith(".py"):
                        continue
                    _sp = os.path.join(r, f)
                    _dp = os.path.join(_dst, os.path.relpath(_sp, _src_root))
                    os.makedirs(os.path.dirname(_dp), exist_ok=True)
                    shutil.copy2(_sp, _dp)
                    _n += 1
            # 密钥外发问题用户拍板（2026-11-23）：调试包只自用、绝不对外发布，
            # 完整性优先——**必须带全部源码**（含 res/_fcpk_key.py），不做排除。
            print(f"调试包: src 源码明文外置 {_n} 个 .py → _internal/src/")
            # 2026-11-23 内网实锤「启动巨慢」：frozen 环境不写 __pycache__，
            # 每次启动全量重编几百个明文 .py（内网再叠杀软逐文件实时扫描，
            # 每个明文读都过一遍引擎）。打包时预编译 .pyc 随包——同解释器
            # 3.14 出的缓存 magic 匹配，运行时 SourceFileLoader 直接命中、
            # 跳过编译；改 .py 调试不受影响（mtime 变了自动失效重编）。
            # 对抗审计修订：①pyc 命中率被 zip 的 DOS 时间戳偶数秒取整打掉
            # （奇数秒 mtime 的源解压后 pyc 判 stale）——先把源 mtime 归一
            # 到偶数秒再编译；②compile_dir 返回 bool 而非计数、失败不抛——
            # 必须显式拦包（a635 精神：编译失败禁止出包）
            import compileall
            _int_dir = os.path.join(app_dir, "_internal")
            for _r, _ds, _fs in os.walk(_int_dir):
                # docenv 不在这里预编译：它的字节码是给嵌入式的 3.12 用的，拿打包
                # 解释器（3.14）编出来的是无用文件，装进包还会把有用的那一份挤掉
                # （2026-11-30 自审 G-7）。它自己的 pyc 由制作脚本按不受时间戳
                # 影响的方式预编译（tools/build_docenv.py）
                _ds[:] = [d for d in _ds if d != "__pycache__"
                          and not (_r == _int_dir and d == "docenv")]
                for _f in _fs:
                    if _f.endswith(".py"):
                        _p = os.path.join(_r, _f)
                        _st = os.stat(_p)
                        _even = int(_st.st_mtime) & ~1
                        os.utime(_p, (_even, _even))
            if not compileall.compile_dir(_int_dir, quiet=2, force=True,
                                          workers=4):
                raise SystemExit("[发布守卫] pyc 预编译失败（源码语法错？）"
                                 "——禁止发布")
            _npc = sum(len([f for f in fs if f.endswith(".pyc")])
                       for _, _, fs in os.walk(_int_dir))
            print(f"调试包: 预编译 pyc 完成（{_npc} 个 .pyc）")
            # 2026-11-24 用户令：debug **也出安装包**（与 release 同一
            # electron-builder 流程，唯一区别=后端带源码明文）。原 zip +
            # electron-shell 目录形态退役——安装包的 extraResources 会把
            # 本目录搬进 resources\backend\，派生布局与 release 完全一致，
            # installer.nsh 的数据保障（保留 resources\backend\data）自动
            # 生效，壳的路径约定也不用改。
            # 2026-11-24：退役形态残留清理。原 zip + electron-shell 目录形态
            # 已不再生成，但开发机 dist 里可能留着旧残留——留着有实害：
            # 双击 dist/前端控制台_debug/前端控制台/前端控制台.exe（无参数）时，
            # src/main.py 的调试包直启分支会向上探测到同级的
            # electron-shell/dist/electron.exe，拉起**旧壳**（界面与当前代码
            # 不符）。构建产物自动生成，删之无损。
            _ddir = os.path.join(BASE, "dist", APP_NAME + "_debug")
            for _stale in ("electron-shell", "ico"):
                _sp = os.path.join(_ddir, _stale)
                if os.path.isdir(_sp):
                    # 不用 ignore_errors：删不掉（旧进程占用）必须吭声，
                    # 否则「旧壳被误拉」的实害原样留存却毫无提示。
                    try:
                        shutil.rmtree(_sp)
                        print("已清理退役残留：%s" % _stale)
                    except OSError as _e:
                        print("[警告] 退役残留未清理干净：%s（%s）——"
                              "退出占用它的进程后重打" % (_sp, _e))
            import glob as _glob
            for _z in _glob.glob(os.path.join(BASE, "dist",
                                              APP_NAME + "_debug-v*.zip")):
                try:
                    os.remove(_z)
                    print("已清理退役残留：%s" % os.path.basename(_z))
                except OSError as _e:
                    print("[警告] 旧 zip 未删除：%s（%s）" % (_z, _e))
            _stamp_harness_version(app_dir)
            print("调试包后端就绪（源码明文）：%s" % app_dir)
            print("下一步由 打包.bat 调 electron-builder 出安装包")
            return dist
        _refresh_offline_claude()   # v3.4.95：离线 claude-code 版本有变即刷新
        _refresh_offline_codegraph()   # a360：codegraph 同款（用户令工具内置——工作机无 npm 实锤）
        # a322：offline_pkg 三处分散资源已统一迁入 offline_assets/（MANIFEST
        # 入库、本体 gitignore），旧 _sync_offline_pkg 双目录同步随之退役；
        # 其尾部的 README 随包复制挪到这里。帮助手册随包两份——spec datas 带进
        # _internal（设置→帮助打开的是这份）与这里的 应用目录根。对外发布版本两份
        # 都换成按标记剔除了内网章节的（tools/editions.py 的 trim_readme）
        _readme_src = os.path.join(BASE, "README.md")
        try:
            if public:
                with open(_readme_src, encoding="utf-8-sig") as _f:
                    _readme = editions.trim_readme(_f.read())
                for _dst in (os.path.join(app_dir, "_internal", "README.md"),
                             os.path.join(app_dir, "README.md")):
                    with open(_dst, "w", encoding="utf-8", newline="\n") as _f:
                        _f.write(_readme)
            else:
                shutil.copy2(_readme_src, os.path.join(app_dir, "README.md"))
        except OSError:
            pass
        # v4.1（用户拍板）：WebView2 不再随包（换壳 P4 后 Electron 自带
        # Chromium，该项整体退役）；离线资源包 .fcpk 只保留可选集成
        # （node/git/claude/codegraph/onlyoffice/pydeps）。
        # 发布包随之从 318MB 降到约 65MB。
        # v4.1 换壳（Electron 迁移 P1，用户拍板）：资源加密链退役——web/ 由
        # spec datas 明文直带 _internal/web（磁盘 serve：secure_boot 见无
        # .fcenc 自动空转、FC_MEM_WEB 空、Flask 落磁盘读，运行时零改动）。
        # Cython pyd 外置**保留**（防抄=机器码层，与加密解耦的独立开关）。
        # 原 AES-GCM 链（encrypt_pkg → .fcenc → 启动自解密进内存）不再调用；
        # .fcdebug 哨兵照写——selftest 的「明文磁盘 serve」分支语义正好覆盖
        # 本形态（pyd src + 明文 web），省一个第三态
        try:
            from tools.encrypt_pkg import _stage_src_pyd
            # 裁掉的功能域不进包（编译缓存照旧全量，留给内部版）
            _n = _stage_src_pyd(app_dir, BASE,
                                skip_dirs=tuple(editions.spec()["trim_domains"]))
            print("pyd 外置: %d 个（web 明文直带——资源加密已随换壳退役）" % _n)
        except Exception as e:
            # a635（用户实锤 v2.4.4 死包启动 ModuleNotFoundError: src.version）：
            # 原来是「打印警告照常发布」——Cython 编译失败时 _internal/src/ 一个
            # pyd 都没有，包照发，同事装上必崩。编译是发布必经步骤，
            # 失败即停发，不许产出残缺包。
            raise SystemExit("[发布守卫] Cython 编译失败，禁止发布：%s" % e)
        try:
            open(os.path.join(app_dir, "_internal", ".fcdebug"), "w").close()
        except OSError:
            pass
        # a635 + 2026-12-02 模块化审查加固：逐文件核对 _internal/src/ 的 pyd
        # 集合与 _py_sources() 一一对应——既拦「缺 pyd（空包/漏编）」，也拦
        # 「多出旧 pyd（搬家后缓存残留，会掩盖旧路径引用 bug）」。对外发布版本按
        # 本版应进包的源核对（edition_py_sources：全量减去裁掉的域）——裁掉的域
        # 若有 pyd 混进来，在这里按「多出 pyd」拦下
        from tools.cythonize_build import verify_staged, edition_py_sources
        _src_dir = os.path.join(app_dir, "_internal", "src")
        _probs = verify_staged(_src_dir, edition_py_sources())
        if _probs:
            _head = "\n  ".join(_probs[:8])
            _more = ("\n  ... 共 %d 处" % len(_probs)) if len(_probs) > 8 else ""
            raise SystemExit(
                "[发布守卫] _internal/src/ 的 pyd 与源码不一致——禁止发布"
                "（如为缓存残留可清理 build/_cython/src/ 后重打）：\n  %s%s"
                  % (_head, _more))
        print("[发布守卫] src pyd 逐文件校验通过（%d 个，与源码一致）" % _n)
        if public:
            # 包的内容到这里齐了（web / src pyd / 帮助手册）：对外发布版本的守卫——
            # 工程自己的文件里不许有未登记的内网标识
            _check_internal_markers(app_dir)
        _stamp_harness_version(app_dir)
        # 这里不再打升级 zip（2026-12-01 用户令：发布与在线升级全部走安装包）。安装包
        # 由 打包.bat 的第 2 步（electron-builder）出，第 3 步 build.py --publish 发布到
        # dist/releases/——那时安装包才存在，所以发布不能放在这里
        if public:
            # 对外发布版本不出离线资源包：包的内容（claude-code / codegraph / node /
            # git / 文档工具…）与发行版无关，内部版发布流出的那一份照常可用；它写在
            # dist/releases/，对外版不进那个目录
            print("[对外发布版本] 不出离线资源包（与发行版无关，内部版的那一份照常可用）")
        else:
            _build_offline_fcpk()    # v4.1：统一加密离线资源包（.fcpk）
        return dist
    else:
        print("打包失败：未找到 exe")
        return None


def _trim_edition_paths(app_dir):
    """对外发布版本：PyInstaller 把 web/、ico/ 整目录收了进来，裁掉的功能域目录与
    随域文件（tools/editions.py 的 trimmed_rel_paths）在这里清掉。清不掉就地停——
    带着内网功能的包不许往下走。"""
    intdir = os.path.join(app_dir, "_internal")
    for rel in editions.trimmed_rel_paths():
        p = os.path.join(intdir, *rel.split("/"))
        if os.path.isdir(p):
            shutil.rmtree(p)
        elif os.path.exists(p):
            os.remove(p)
        else:
            continue             # 没进包（后端 src/<域> 摆 pyd 时就不拷）
        if os.path.exists(p):
            raise SystemExit("[发布守卫] 对外发布版本裁不掉 %s（被别的程序占用？）——"
                             "带着内网功能的包禁止发布" % p)
        print("[对外发布版本] 已裁掉 %s" % rel)


def _check_internal_markers(app_dir):
    """对外发布版本的发布守卫：包里工程自己的文件（_internal 下的 src / web / ico /
    帮助手册 / skills）不许有内网标识——**零容忍**，命中一处就禁止发布，没有登记
    放行的口子（2026-12-05 用户令）。标识清单在 tools/editions.py。

    壳的源码不在这个包里（它在 electron-builder 出的 app.asar，那时才存在）：由
    源码树预演守卫（全量测试里的 tests/test_trim_internal_features.py，按打包配置
    的 files 清单连壳一起扫）与 打包.bat 的 asar 守卫（internal 目录必须在内部版、
    必须不在对外版）把关。"""
    hits = editions.marker_hits(editions.package_items(app_dir))
    if hits:
        _head = "\n  ".join("%s：%s" % h for h in hits[:20])
        _more = ("\n  ... 共 %d 处" % len(hits)) if len(hits) > 20 else ""
        raise SystemExit(
            "[发布守卫] 对外发布版本的包里还有内网标识——禁止发布：\n  %s%s\n"
            "  处理：是内网功能的就裁掉，或挪进被裁的域 / 由域在运行时登记；缺省值换成"
            "对外的通用写法（见 tools/editions.py 的说明）" % (_head, _more))


def _sync_electron_version():
    """把 src/core/version.py 的 APP_VERSION 同步进 electron/package.json。

    2026-11-24 用户实锤：安装包叫「调试版-Setup-0.1.0」，而工具版本是
    2.4.4。根因是 electron-builder 的产品版本只认 electron/package.json 的
    `version`（配置文件里**不允许** version 键，schema 无此项），那份是壳的
    占位 0.1.0，与 APP_VERSION 从来没连过——release 包同样中标。
    semver 原样写入；只有不同才改文件，避免每次打包都碰 git 工作区。
    """
    sys.path.insert(0, BASE)
    from src.core.version import APP_VERSION
    path = os.path.join(BASE, "electron", "package.json")
    lock = os.path.join(BASE, "electron", "package-lock.json")
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    # 精确替换顶层 version 字段（electron/package.json 只有一处，见守卫）
    n = raw.count('"version"')
    if n != 1:
        raise SystemExit("[发布守卫] electron/package.json 的 \"version\" 出现"
                         " %d 次（应恰好 1 次），拒绝猜测改哪个" % n)
    new = re.sub(r'("version"\s*:\s*)"[^"]*"', r'\1"%s"' % APP_VERSION, raw,
                 count=1)
    changed = new != raw
    if changed:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(new)
    # package-lock 的根版本同步跟走（另两处 "version" 是自身条目与依赖，
    # 只改顶层与 packages[""]——按 JSON 结构改，不做文本替换）
    try:
        import json
        with open(lock, encoding="utf-8") as f:
            lk = json.load(f)
        hit = False
        if lk.get("version") != APP_VERSION:
            lk["version"] = APP_VERSION
            hit = True
        _root = lk.get("packages", {}).get("")
        if _root is not None and _root.get("version") != APP_VERSION:
            _root["version"] = APP_VERSION
            hit = True
        if hit:
            with open(lock, "w", encoding="utf-8", newline="\n") as f:
                json.dump(lk, f, ensure_ascii=False, indent=2)
                f.write("\n")
    except (OSError, ValueError) as e:
        print("[警告] package-lock.json 版本同步跳过：%s" % e)
    print(("壳版本已同步：" if changed else "壳版本已对齐：")
          + "electron/package.json -> %s（源自 src/core/version.py）" % APP_VERSION)


def _stamp_harness_version(app_dir):
    """把 git 推导的 harness 版本盖进包（用户实锤 exe 显示 a467 旧常量：
    frozen 无 .git 只能手 bump，80 个提交没人记得）。章落 _internal/
    harness_version.txt，_git_harness_version 的 frozen 分支读它——与
    源码 git 推导同源同格式（4.1.0-aNNN-<hash>）。"""
    sys.path.insert(0, BASE)
    try:
        from src.harness.version import _git_version_sync
    except Exception as e:
        raise SystemExit("[发布守卫] harness 版本盖章导入失败（%r）"
                         "——检查 src/harness 可导入性" % e)
    v = _git_version_sync(BASE)
    if not v:
        print("==============================================")
        print("[严重警告] harness 版本盖章取不到（git 异常/超时？）")
        print("  包内将回退兜底常量——exe 里显示旧版本号的老病会复发！")
        print("==============================================")
        return
    with open(os.path.join(app_dir, "_internal", "harness_version.txt"),
              "w", encoding="utf-8") as f:
        f.write(v + "\n")
    print("harness 版本盖章:", v)


_PUBLISH_WAIT = 90.0     # 刚复制完的安装包（一百多 MB）就位：安全软件扫它可能要几十秒


def _replace_wait(src, dst, budget=None):
    """os.replace：刚写完的文件（安装包、清单）可能正被安全软件扫描，报 WinError 5
    时按上界等它扫完再换名。裸调一次失败就放弃 = 发布做到一半失败、releases 里还
    留着 .part。同类等待在 res_install / build_docenv / app_state.replace_retry 各有
    一份；打包脚本不引用 app_state（导入它会走启动期逻辑），所以这里自带一份。"""
    import time
    budget = _PUBLISH_WAIT if budget is None else budget
    t0, delay = time.time(), 0.2
    while True:
        try:
            return os.replace(src, dst)
        except PermissionError:
            if time.time() - t0 >= budget:
                raise
            time.sleep(delay)
            delay = min(delay * 1.5, 2.0)


def _publish_setup():
    """把安装包发布到 dist/releases/（供「升级分发服务」与同事端的在线升级）。

    2026-12-01 用户令：升级 zip 这个不要，发布完全用安装包。原先的 _publish() 把后端
    应用目录打成 <名字>-v<版本>.zip + 清单——那是 v2.3.0 的 PyInstaller 单体形态；换壳
    P4 之后主程序是 Electron 壳，zip 升级器在安装包形态下会把 resources\\backend\\
    当成整个应用去替换（壳不换、起不来）。现在清单里登记的是 electron-builder 出的
    安装包，同事端由 updater.py 下载后交给壳去装（见那边的说明）。

    由 打包.bat 在第 2 步（electron-builder 出安装包）之后调：build.py --publish。
    安装包此时才存在，所以发布不能放在 build() 里。做法：dist/electron_setup/ 的
    安装包复制一份到 dist/releases/，算 sha256（同事端校验用）与 sha1（门户沿用），
    写 manifest.json，归档 notes-v<版本>.md；顺手清掉 releases 里旧的升级 zip。"""
    # 对外发布版本不进发布流（打包.bat 选 3 不走 --publish）：它的安装包在另一个目录，
    # 而这里的清单是给内部版的在线升级用的——两个发行版安装身份相同，不能互相覆盖安装。
    # 环境里残留着 FC_EDITION=public 时在这里拦下
    if editions.is_public():
        raise SystemExit("[发布] 对外发布版本不进发布流（不发布、不出资源包）——"
                         "确认是不是环境里残留了 FC_EDITION=public")
    import datetime
    import hashlib
    import json
    sys.path.insert(0, BASE)
    from src.core.version import APP_VERSION
    name = "%s-Setup-%s.exe" % (APP_NAME, APP_VERSION)
    src = os.path.join(BASE, "dist", "electron_setup", name)
    if not os.path.isfile(src):
        raise SystemExit("[发布] 找不到安装包 %s——先跑 打包.bat 的前两步（后端正包 + "
                         "electron-builder）" % src)
    rel = os.path.join(BASE, "dist", "releases")
    os.makedirs(rel, exist_ok=True)
    dst = os.path.join(rel, name)
    # **发布必须原子**（对抗审计 P2）：原来直接 copy2 到最终名——同版本重打时
    # 会把正在被客户端下载的安装包原地截断重写（拿到半截包），复制中途失败还会
    # 在 releases 留下同名半成品。改为先落 .part、大小校验后 os.replace。
    part = dst + ".part"
    shutil.copy2(src, part)
    if os.path.getsize(part) != os.path.getsize(src):
        os.remove(part)
        raise SystemExit("[发布] 安装包复制不完整：%s" % part)
    _replace_wait(part, dst)       # 刚复制完的大文件多半正被扫描：带上界等
    h256, h1 = hashlib.sha256(), hashlib.sha1()
    with open(dst, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h256.update(chunk)
            h1.update(chunk)
    # 说明唯一来源（2026-12-02 用户令：发布说明全部移到 docs/release-notes/，
    # 门户也从那里读）：认 docs/release-notes/notes-v<APP_VERSION>.md；没有就留空，
    # 发布页该版显示「未写更新说明」。**不再由打包生成归档**——那份文件由用户
    # 手动维护（写好放 docs/release-notes/ 即可），打包只读取、不覆盖。
    # 截断线 4000（v4.0.1）：发布页/更新弹窗两侧都是 max-height+滚动区，放宽上限
    # 只是少丢内容，不会撑破版面。
    notes = ""
    notes_file = os.path.join(BASE, "docs", "release-notes",
                              "notes-v%s.md" % APP_VERSION)
    if os.path.exists(notes_file):
        try:
            with open(notes_file, encoding="utf-8") as f:
                notes = f.read().strip()[:4000]
        except OSError:
            pass
    manifest = {
        "version": APP_VERSION,
        "file": name,
        "format": "setup",
        # 清单属于哪个发行版：客户端检查 / 下载 / 安装前都拿它和自己比（src/sys/updater.py
        # 的发行版闸）——两个发行版本不能互相覆盖安装。老客户端不认这个字段，无影响
        "edition": editions.current(),
        "sha256": h256.hexdigest(),
        "sha1": h1.hexdigest(),
        "size": os.path.getsize(dst),
        "date": datetime.date.today().isoformat(),
        "notes": notes,
    }
    # manifest 也走「临时文件 + replace」：写到一半被客户端读到就是非法 JSON
    mpath = os.path.join(rel, "manifest.json")
    mtmp = mpath + ".tmp"
    with open(mtmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    _replace_wait(mtmp, mpath, 8.0)     # 小文件：只等短暂占用
    # 旧的升级 zip 不再产出；留在发布目录里会让门户和老客户端继续去拿——清掉。
    # **必须放在 manifest 成功落盘之后**（审计 P2）：原来先删 zip——后续任一步
    # 失败时旧 manifest 会指向已被删除的 zip，老客户端拿到死链。
    for n in os.listdir(rel):
        if n.startswith(APP_NAME + "-v") and n.endswith(".zip"):
            try:
                os.remove(os.path.join(rel, n))
                print("  已清掉旧的升级 zip：%s" % n)
            except OSError:
                pass
    try:
        from src.sys.update_server import _lan_ip, PORT
        addr = "http://%s:%s/" % (_lan_ip(), PORT)
    except Exception:
        addr = ""
    print("\n[已发布] v%s → %s (%d MB)" % (APP_VERSION, dst, manifest["size"] // 1048576))
    print("  sha256: %s" % manifest["sha256"])
    if addr:
        print("  同事升级地址: %s（需在设置里开启「升级分发服务」）" % addr)
    print("  说明文件: docs/release-notes/notes-v%s.md（本次 %s）" % (
        APP_VERSION, "已带" if notes else
        "未写——发布页该版将无更新说明，发布前写好放 docs/release-notes/"))
    print("  装着旧版（zip 升级器）的同事：请在发布页手动下载安装包安装一次，之后可在工具里在线升级")

def _refresh_offline_codegraph():
    """a360（用户实锤「说好的工具内置呢」）：codegraph 本体从 npm 全局刷到
    offline_assets/codegraph/（平台 bundle：node.exe + lib，自带运行时——
    同事机零 npm 依赖）。与 claude-code 同款版本比对 + robocopy 镜像。"""
    import json
    cands = [
        os.path.join(os.environ.get("APPDATA", ""), "npm", "node_modules",
                     "@colbymchenry", "codegraph", "node_modules",
                     "@colbymchenry", "codegraph-win32-x64"),
    ]
    try:
        # S37-12（P4）：list 形态 CreateProcess 不解析 .cmd 且 npm 无 npm.exe
        # ——Windows 恒 FileNotFoundError，自定义前缀兜底从未生效
        from shutil import which as _sh_which   # P-23 干跑修正：模块不可调用
        _npm = _sh_which("npm") or ""
        out = (subprocess.check_output([_npm, "root", "-g"], text=True,
                                       stderr=subprocess.DEVNULL, timeout=20).strip()
               if _npm else "")
        if out:
            cands.append(os.path.join(out, "@colbymchenry", "codegraph",
                                      "node_modules", "@colbymchenry",
                                      "codegraph-win32-x64"))
    except Exception:
        pass
    src = next((c for c in cands
                if os.path.isfile(os.path.join(c, "node.exe"))
                and os.path.isdir(os.path.join(c, "lib"))), None)
    if not src:
        print("offline codegraph: 未找到本机安装，跳过版本刷新")
        return

    def _ver(d):
        try:
            with open(os.path.join(d, "lib", "package.json"), encoding="utf-8") as f:
                return json.load(f).get("version") or ""
        except Exception:
            try:
                with open(os.path.join(d, "package.json"), encoding="utf-8") as f:
                    return json.load(f).get("version") or ""
            except Exception:
                return ""

    dst = os.path.join(BASE, "offline_assets", "codegraph")
    src_v, dst_v = _ver(src), _ver(dst)
    if not src_v or src_v == dst_v:
        print(f"offline codegraph: {dst_v or '无'} 与本机一致，无需刷新")
        return
    print(f"offline codegraph: {dst_v or '无'} → {src_v} 刷新 …")
    rc = subprocess.call(["robocopy", src, dst, "/MIR", "/NFL", "/NDL", "/NJH",
                          "/NJS", "/NP"], creationflags=0x08000000)
    # R34-3b：robocopy 0-7 成功码；>7（8+，真失败）不能报「刷新完成」
    # ——失败时离线副本处于半镜像态，必须显式报错（claude 段同款判定）
    if rc > 7:
        print(f"offline codegraph: ✗ 刷新失败（robocopy rc={rc}，副本可能不完整）")
    else:
        print(f"offline codegraph: 刷新完成（robocopy rc={rc}）")


def _refresh_offline_claude():
    """v3.4.95（用户需求「打包时 claude 版本也重新更新，如果有变化的话」）：
    本机 npm 全局的 @anthropic-ai/claude-code 与 offline_assets/claude-code
    比对版本，不同则 robocopy /MIR 镜像刷新——离线安装资源不再停留在首次
    打包时的旧版。找不到本机安装（CI/未装）静默跳过。"""
    import json
    cands = [
        os.path.join(os.environ.get("APPDATA", ""), "npm", "node_modules",
                     "@anthropic-ai", "claude-code"),
    ]
    try:   # npm 前缀自定义过的机器
        # S37-12（P4）：list 形态 CreateProcess 不解析 .cmd 且 npm 无 npm.exe
        # ——Windows 恒 FileNotFoundError，自定义前缀兜底从未生效
        from shutil import which as _sh_which   # P-23 干跑修正：模块不可调用
        _npm = _sh_which("npm") or ""
        out = (subprocess.check_output([_npm, "root", "-g"], text=True,
                                       stderr=subprocess.DEVNULL, timeout=20).strip()
               if _npm else "")
        if out:
            cands.append(os.path.join(out, "@anthropic-ai", "claude-code"))
    except Exception:
        pass
    src = next((c for c in cands if os.path.isfile(os.path.join(c, "package.json"))), None)
    if not src:
        print("offline claude-code: 未找到本机安装，跳过版本刷新")
        return
    def _ver(d):
        try:
            with open(os.path.join(d, "package.json"), encoding="utf-8") as f:
                return json.load(f).get("version") or ""
        except Exception:
            return ""
    dst = os.path.join(BASE, "offline_assets", "claude-code")
    src_v, dst_v = _ver(src), _ver(dst)
    if not src_v or src_v == dst_v:
        print(f"offline claude-code: {dst_v or '无'} 与本机一致，无需刷新")
        return
    print(f"offline claude-code: {dst_v or '无'} → {src_v} 刷新 …")
    # robocopy /MIR 镜像（几百 MB 级，Windows 自带，比 copytree 快且可续传）
    rc = subprocess.call(["robocopy", src, dst, "/MIR", "/NFL", "/NDL", "/NJH",
                          "/NJS", "/NP"], timeout=1800)
    if rc > 7:   # 0-7 均为成功档
        print(f"⚠ claude-code 刷新失败 (robocopy rc={rc})")



# ---------------------------------------------------------------------------
# v4.1：统一离线资源包 .fcpk（用户拍板：WebView2 移出发布包，格式统一+加密）
# ---------------------------------------------------------------------------

# ---- a201→a407：billion-context 移出默认打包链（用户令：内网装不上，
# 默认包不背 200MB；唯一安装入口=代理面板联网 npm 装——见 src/net/proxy.py
# 的 /api/proxy/bili_install）。原 _prep_bili_dir 组装器随之退役。 ----


def _offline_sources(kinds=None):
    """收集离线资源清单。返回 [(src_path, arcname, kind, mode, link_from)]。

    kinds=None 收全量；否则只收这些 kind（用户拍板：默认全量，需要时可只打
    某几项，如 --kinds claude 单独出 270MB 的小包给只缺 Claude 的同事）。

    mode 取舍（实测压缩率）：.msi/.zip/.whl 已压缩过（1.01~1.05，再压反而
    变大）→ raw；.exe/.dll 值得压（Git 1.03、claude.exe 0.57）→ 只有明确的
    DLL/EXE 用 deflate。
    """
    want = set(kinds) if kinds else None

    def _take(k):
        return want is None or k in want

    src = os.path.join(BASE, "offline_assets")
    out = []
    inst = os.path.join(src, "install")
    if os.path.isdir(inst):
        for name in sorted(os.listdir(inst)):
            p = os.path.join(inst, name)
            if not os.path.isfile(p):
                continue
            low = name.lower()
            if low.endswith((".msi", ".zip", ".whl", ".tar.gz")):
                mode = "raw"
            elif low.endswith(".exe"):
                mode = "deflate"
            else:
                continue
            if low.startswith("git-"):
                kind = "git"
            elif low.startswith("node-"):
                kind = "node"
            else:
                continue
            if _take(kind):
                out.append((p, "install/" + name, kind, mode, None))
    if os.path.isdir(src):
        # a407：bili 不再入包（唯一入口=代理面板联网装）
        cg = os.path.join(src, "codegraph")
        if os.path.isdir(cg) and _take("codegraph"):
            # a360：codegraph 平台 bundle（node.exe+lib 自带运行时）整目录
            # 全收（bili/claude 同款教训：挑扩展名装出空壳）
            for r, ds, fs in os.walk(cg):
                ds.sort()
                ds[:] = [d for d in ds
                         if not (os.stat(os.path.join(r, d)).st_file_attributes or 0) & 0x400]
                for f in sorted(fs):
                    p2 = os.path.join(r, f)
                    arc = "codegraph/" + os.path.relpath(p2, cg).replace("\\", "/")
                    low = f.lower()
                    mode = ("deflate" if low.endswith(
                        (".exe", ".dll", ".node", ".cjs", ".js", ".json",
                         ".ts", ".cts", ".mts", ".mjs", ".map"))
                        else "raw")
                    out.append((p2, arc, "codegraph", mode, None))
        cc = os.path.join(src, "claude-code")
        if os.path.isdir(cc) and _take("claude"):
            # 全审 B4 实锤（严重）：早前只收 .exe/.node/.dll，把
            # package.json / cli-wrapper.cjs / install.cjs / LICENSE 等全丢了
            # ——装出来是「只有两个 exe 的空壳」，claude 起不来、版本号也读
            # 不到，还会把用户现有可用安装 rmtree 掉。改为**整目录全收**：
            # 已压缩的二进制用 deflate，其余（json/js/md）用 raw。
            first_exe = None
            for r, ds, fs in os.walk(cc):
                ds.sort()
                for f in sorted(fs):
                    p = os.path.join(r, f)
                    arc = ("claude-code/"
                           + os.path.relpath(p, cc).replace("\\", "/"))
                    low = f.lower()
                    mode = ("deflate" if low.endswith(
                        (".exe", ".dll", ".node", ".cjs", ".js", ".json"))
                        else "raw")
                    link = None
                    if low == "claude.exe":
                        if first_exe is None:
                            first_exe = arc
                        else:
                            link = first_exe
                    out.append((p, arc, "claude", mode, link))
        # a309R：OnlyOffice DS 安装包（kind=onlyoffice）——a322 迁入
        # offline_assets/onlyoffice/。打包机没下载过则包不含
        oo = os.path.join(src, "onlyoffice",
                          "onlyoffice-documentserver.exe")
        if os.path.isfile(oo) and _take("onlyoffice"):
            out.append((oo, "install/onlyoffice-documentserver.exe",
                        "onlyoffice", "raw", None))
        pd = os.path.join(src, "pydeps")
        if os.path.isdir(pd) and _take("pydeps"):
            for f in sorted(os.listdir(pd)):
                p = os.path.join(pd, f)
                if os.path.isfile(p):
                    out.append((p, "pydeps/" + f, "pydeps", "raw", None))
        # D（2026-11-23 用户拍板）：Electron 运行时 zip 入包——内网源码/
        # 调试形态无网也能起壳（正常发布走 Setup.exe 自带）。zip 已压缩
        # → raw；版本须与 electron/package.json 的 devDependency 对齐
        el = os.path.join(src, "electron")
        if os.path.isdir(el) and _take("electron"):
            for f in sorted(os.listdir(el)):
                if f.lower().endswith(".zip"):
                    out.append((os.path.join(el, f), "electron/" + f,
                                "electron", "raw", None))
    # 文档工具的三项（D07；设计 6.9.3）：offline_assets/<kind>/ 整树，解到
    # staging/<kind>/，安装器按同一个目录名落位（res_install._DOC_TOOLS）。
    # 资源本体由用户跑 tools/fetch_doc_tools.py 恢复，不入库。
    # 跳过 junction / 符号链接目录（同 codegraph 的做法）：镜像解出来的
    # LibreOffice 树里如果有，跟着走会收进包外的内容
    for kind in ("pandoc", "poppler", "libreoffice"):
        d = os.path.join(src, kind)
        if not os.path.isdir(d) or not _take(kind):
            continue
        # 已压缩过的格式原样存，其余（exe / dll / py / xcu / 文本）都值得压
        # （2026-11-30 自审 G-13：原来只有 exe / dll 压，LibreOffice 的 .py、
        # 注册表 .xcd、帮助文档都按原样进包，包白白大了一圈）
        _raw = (".png", ".jpg", ".jpeg", ".gif", ".zip", ".gz", ".7z", ".cab", ".msi",
                ".whl", ".jar", ".woff", ".woff2", ".ttf", ".otf", ".ttc", ".pdf", ".rdb")

        def _walk_error(err):
            # 读不了的子目录不能静默跳过：包里缺了文件没人知道
            raise SystemExit("[离线包] %s 读不了，打出来的包会缺文件：%s" % (kind, err))
        for r, ds, fs in os.walk(d, onerror=_walk_error):
            ds.sort()
            ds[:] = [x for x in ds
                     if not (os.stat(os.path.join(r, x)).st_file_attributes or 0) & 0x400]
            for f in sorted(fs):
                p2 = os.path.join(r, f)
                if (os.stat(p2).st_file_attributes or 0) & 0x400:
                    continue          # 连接点 / 符号链接的文件：不跟着读
                arc = kind + "/" + os.path.relpath(p2, d).replace("\\", "/")
                mode = "raw" if f.lower().endswith(_raw) else "deflate"
                out.append((p2, arc, kind, mode, None))
    return out


def _ensure_fcpk_key():
    """对抗审计修正：仓库不再携带口令——首次 --offline 生成随机密钥到
    gitignored 的 src/res/_fcpk_key.py，之后复用（旧包可读）。
    若构建机仍留有搬家前的旧路径 src/_fcpk_key.py 而新路径缺失，自动迁移复用。"""
    import secrets
    import shutil
    kp = os.path.join(BASE, "src", "res", "_fcpk_key.py")
    if os.path.isfile(kp):
        return kp
    legacy = os.path.join(BASE, "src", "_fcpk_key.py")
    if os.path.isfile(legacy):
        os.makedirs(os.path.dirname(kp), exist_ok=True)
        shutil.copy2(legacy, kp)
        print("[fcpk] 已从旧位置 src/_fcpk_key.py 迁移复用资源包密钥到 src/res/_fcpk_key.py")
        return kp
    pw = secrets.token_hex(16)
    with open(kp, "w", encoding="utf-8") as f:
        f.write("# -*- coding: utf-8 -*-\n"
                "# build.py 自动生成（勿提交勿手改）\n"
                "BUILD_KEY = %r\n" % pw)
    print("[fcpk] 已生成资源包密钥 src/res/_fcpk_key.py（gitignored）")
    return kp


def _password_fingerprint():
    """口令指纹（进资源包指纹——口令换了必须重打，旧包新 exe 读不了）。"""
    import hashlib as _hl
    from src.res.fcpk import _password
    try:
        return _hl.sha256(_password().encode("utf-8")).hexdigest()[:12]
    except Exception:
        return "nokey"


# 资源包有意不再收的 kind：bili→代理面板联网装；webview2/dotnet→换壳 P4 后不再是
# 工具依赖（Electron 自带 Chromium，无 pythonnet）；electron→2026-12-01 用户令
# 「electron 是不需要的，壳打包方案自带了」（正式/调试安装包都自带 Electron 运行时，
# 资源包里再放一份纯属重复；本机有 zip 时照收，缺了不算缺）。
# _write_offline_manifest 的防丢保留与「全量包缺项」告警共用这一份口径
_OFFLINE_RETIRED = {"bili", "webview2", "dotnet", "electron"}


def _offline_missing_kinds(have, manifest_path=None):
    """全量资源包应当包含、这次却没进包的 kind（按 offline_assets/MANIFEST.json 登记）。

    MANIFEST 的条目 = 本机扫出来的 + 防丢保留的历史条目（a419），所以它是「全量包
    应有哪几项」的口径，而不是本机实况——本体不在盘上的项不进包（_offline_sources
    只收磁盘上有的）。有意退役的 kind（_OFFLINE_RETIRED）不算缺；读不到清单（新检出
    仓库连 MANIFEST 都没有）返回空，不凭空报缺。"""
    import json
    p = manifest_path or os.path.join(BASE, "offline_assets", "MANIFEST.json")
    try:
        with open(p, encoding="utf-8") as f:
            items = (json.load(f) or {}).get("items") or []
    except (OSError, ValueError):
        return []
    want = {str(it.get("kind") or "") for it in items if isinstance(it, dict)}
    want.discard("")
    return sorted(want - set(have) - _OFFLINE_RETIRED)


def _build_offline_fcpk(kinds=None, quiet=False, tag=""):
    """产出 dist/releases/<应用名>-资源包.fcpk（或 -资源包-<tag>.fcpk）。

    kinds=None 打全量；给列表则只打这些。tag 是文件名后缀（preset 传中文
    档名如「基础」，--kinds 传逗号串）。指纹（清单摘要）不变则沿用；
    写完立即全量验签，坏包绝不发布。

    子集包文件名带后缀——否则只打 claude 的小包会覆盖掉 706MB 的
    全量包（用户下次装机拿到的就只剩 claude 了）。
    """
    _ensure_fcpk_key()          # N6：必须在 docstring 之后，否则文档串失效
    import hashlib
    import json                 # 下面读三项的完成记录要用；原先漏了，NameError 被 except 吞掉
    sys.path.insert(0, BASE)
    from src.res import fcpk
    files = _offline_sources(kinds)
    if not files:
        print("资源包: 无可用资源（offline_assets/ 不在或为空——新检出仓库按"
              " offline_assets/MANIFEST.json 恢复资源本体"
              + ("，或不含 %s" % ",".join(kinds) if kinds else "") + "），跳过")
        return None
    # 全量包缺项必须说出来（2026-12-03 用户实锤「打完了，资源包还是这么小」）：
    # 本机 offline_assets/ 里没有本体的项不进包，而这里的输出原先一字不提——
    # 「953 个文件 / 1111 MB」看着是全量，其实只有 claude-code、codegraph、electron
    # 三项，MANIFEST 登记的另外 7 项静默缺席。文档工具三项由 _ensure_doc_tools_cached
    # 在打包前自动补；其余没有自动来源，只能按 MANIFEST 的 url 手动恢复——这里
    # 至少点名，别让人对着一个小的「全量包」猜。沿用旧包的分支同样要提示，所以
    # 放在指纹判断之前
    if not kinds:
        _miss = _offline_missing_kinds({x[2] for x in files})
        if _miss:
            print("[资源包] 注意：本机 offline_assets/ 缺 %d 项，这个包里不含：%s"
                  % (len(_miss), "、".join(_miss)))
            print("[资源包]       按 offline_assets/MANIFEST.json 各项的 url 恢复后"
                  "重打，才是完整的全量包")
    rel = os.path.join(BASE, "dist", "releases")
    os.makedirs(rel, exist_ok=True)
    suffix = ("-" + tag) if tag else ""
    dst = os.path.join(rel, "%s-资源包%s.fcpk" % (APP_NAME, suffix))
    h = hashlib.sha256()
    for p, arc, kind, mode, link in files:
        st = os.stat(p)
        h.update(("%s|%s|%d|%d" % (arc, kind, st.st_size,
                                   int(st.st_mtime))).encode("utf-8"))
    # 密钥变更也要触发重打（对抗审二轮：口令换仓后旧包读不了，指纹却不变
    # → 沿用旧口令包=新 exe 配旧包必失败）
    h.update(_password_fingerprint().encode("utf-8"))
    fp = h.hexdigest()[:16]
    # 指纹文件按产物分开——共用一份会让「刚打完 claude 子集包」把全量包的
    # 指纹覆盖掉，下次全量打包的续用判定就永远失效（白跑几分钟重打 706MB）
    fp_file = os.path.join(rel, "offline-pkg%s.fingerprint" % suffix)
    try:
        with open(fp_file, encoding="utf-8") as f:
            old = f.read().strip()
    except OSError:
        old = ""
    if old == fp and os.path.isfile(dst):
        print("资源包: 内容未变，沿用 %s（%d MB）"
              % (os.path.basename(dst), os.path.getsize(dst) // 1024 // 1024))
        # 包体沿用也要刷新清单：退役 kind（webview2/dotnet）的旧条目必须在
        # MANIFEST 里消失，不能因为「文件没变」把过期清单一直带在仓库里
        _write_offline_manifest()
        return dst
    total_bytes = sum(os.path.getsize(p) for p, *_ in files)
    print("资源包: 打包 %d 个文件 / %.0f MB（加密 + 压缩，需数分钟）…"
          % (len(files), total_bytes / 1024 / 1024))
    resources = []
    # 三项（Pandoc / Poppler / LibreOffice）的版本号跟着进包（设计 6.9.2：已装且
    # 版本一致才跳过，安装侧 res_install.install_from 读它）。来源是取包脚本的
    # 完成记录 offline_assets/.doc_tools.json——记的是**实际解出来**的那个包；
    # 记录缺失或旧记录没记版本时不带这个字段，安装侧按旧规矩「已装就跳过」
    try:
        with open(os.path.join(BASE, "offline_assets", ".doc_tools.json"),
                  encoding="utf-8") as f:
            _doc_rec = json.load(f) or {}
    except Exception:
        _doc_rec = {}
    _doc_ver = {str(k): str(v.get("version") or "")
                for k, v in _doc_rec.items() if isinstance(v, dict)}
    for kind in ("node", "git", "claude", "codegraph",
                 "onlyoffice", "pydeps", "electron",
                 "pandoc", "poppler", "libreoffice"):   # 后三项：文档工具（D07）
        n = sum(1 for x in files if x[2] == kind)
        if n:
            rec = {"kind": kind, "files": n}
            if _doc_ver.get(kind):
                rec["version"] = _doc_ver[kind]
            resources.append(rec)
    w = fcpk.FcpkWriter(dst, resources=resources)
    try:
        # 进度条：按已写字节/总字节单行刷新（706MB~1.6GB 数分钟，只有首尾
        # 两行输出的黑盒体验被用户实锤）。每 pct 变化节流打印
        done_bytes = 0
        last_pct = -1
        for p, arc, kind, mode, link in files:
            w.add_file(p, arc, kind=kind, mode=mode, link_from=link)
            done_bytes += os.path.getsize(p)
            pct = int(done_bytes * 100 / total_bytes) if total_bytes else 100
            if pct != last_pct:
                print("\r资源包: 写入中 %3d%%  (%d / %d MB)"
                      % (pct, done_bytes // 1048576, total_bytes // 1048576),
                      end="", flush=True)
                last_pct = pct
        print()
        w.close()
    except Exception as e:
        print("资源包: 打包失败 %s" % e)
        # C4（全审）：早前删的是最终产物 dst，而写入用的是 dst+".building"
        # ——中途失败会把上一版可用的 673MB 好包删掉。只清临时文件。
        for _tmp in (dst + ".building", dst + ".tmp2"):
            try:
                os.remove(_tmp)
            except OSError:
                pass
        return None
    print("资源包: 验签 …")
    r = fcpk.FcpkReader(dst)
    r.verify_all()
    r.close()
    try:
        with open(fp_file, "w", encoding="utf-8") as f:
            f.write(fp)
    except OSError:
        pass
    sz = os.path.getsize(dst)
    print("资源包: 已发布 → %s (%d MB)" % (dst, sz // 1024 // 1024))
    _write_offline_manifest()
    return dst


def _write_offline_manifest():
    """a322（用户需求：资源本体不入 git，清单入 git）：扫描 offline_assets/
    生成 MANIFEST.json——新检出机器按清单的 url/note 恢复资源本体。
    单文件条目记 sha256（安装器类 <100MB）；目录类（claude-code/
    codegraph）记 version+文件数+总大小，不逐文件哈希。
    """
    import hashlib
    import json
    import time
    A = os.path.join(BASE, "offline_assets")
    if not os.path.isdir(A):
        print("manifest: offline_assets/ 不存在，跳过")
        return None

    def _sha256(p):
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    def _dirstat(d):
        n = sz = 0
        for r, _, fs in os.walk(d):
            for f in fs:
                try:
                    sz += os.path.getsize(os.path.join(r, f)); n += 1
                except OSError:
                    pass
        return n, sz

    def _pkgver(d):
        try:
            with open(os.path.join(d, "package.json"), encoding="utf-8") as f:
                return json.load(f).get("version") or ""
        except Exception:
            return ""

    items = []
    inst = os.path.join(A, "install")
    urls = {  # 在线恢复/在线安装同源（a322 批2 在线安装复用）
        "git": "https://github.com/git-for-windows/git/releases/download/"
               "v2.55.0.windows.5/Git-2.55.0.5-64-bit.exe",
        "node": "https://nodejs.org/dist/v24.19.0/node-v24.19.0-x64.msi",
    }
    if os.path.isdir(inst):
        for name in sorted(os.listdir(inst)):
            p = os.path.join(inst, name)
            if not os.path.isfile(p):
                continue
            low = name.lower()
            kind = ("git" if low.startswith("git-") else
                    "node" if low.startswith("node-") else
                    "onlyoffice" if "onlyoffice" in low else None)
            if not kind:
                continue
            url = urls.get(kind, "")
            if kind == "node" and low.endswith(".zip"):
                # urls 表只列了 msi 直链；zip 按文件名推自己的官方地址
                # （node-v24.19.0-win-x64.zip → dist/v24.19.0/ 同目录）
                _v = name.split("-win-")[0] if "-win-" in name else ""
                url = ("https://nodejs.org/dist/%s/%s" % (_v, name)) if _v else ""
            items.append({"kind": kind, "file": "install/" + name,
                          "size": os.path.getsize(p), "sha256": _sha256(p),
                          "url": url,
                          "note": "官方直链，在线安装同源" if urls.get(kind)
                                  else "官网下载页获取"})
    oo = os.path.join(A, "onlyoffice", "onlyoffice-documentserver.exe")
    if os.path.isfile(oo):
        items.append({"kind": "onlyoffice", "file": "onlyoffice/"
                      "onlyoffice-documentserver.exe",
                      "size": os.path.getsize(oo), "sha256": _sha256(oo),
                      "url": "https://www.onlyoffice.com/download.aspx",
                      "note": "DS 安装器；在线安装用官方 download.aspx 直链"})
    # D：Electron 运行时 zip（版本读 electron/package.json 对齐声明）
    _ev = ""
    try:
        with open(os.path.join(BASE, "electron", "package.json"),
                  encoding="utf-8") as _f:
            _ev = (json.load(_f).get("devDependencies") or {}).get("electron") or ""
    except Exception:
        pass
    eld = os.path.join(A, "electron")
    if os.path.isdir(eld):
        for f in sorted(os.listdir(eld)):
            p = os.path.join(eld, f)
            if os.path.isfile(p) and f.lower().endswith(".zip"):
                items.append({"kind": "electron", "file": "electron/" + f,
                              "size": os.path.getsize(p), "sha256": _sha256(p),
                              "url": "https://npmmirror.com/mirrors/electron/"
                                     + (f.split("-")[1].lstrip("v")
                                        if "-v" in f else "") + "/" + f,
                              "note": "Electron 运行时（devDependency %s）——"
                                      "源码形态离线起壳用；正式包与调试包都是 "
                                      "安装包，壳自带，不需要这一项" % _ev})
    # a407：bili 不再入清单（移出默认包）
    for kind, sub in (("claude", "claude-code"),
                      ("codegraph", "codegraph")):
        d = os.path.join(A, sub)
        if not os.path.isdir(d):
            continue
        n, sz = _dirstat(d)
        # a419（用户实锤：codegraph 条目被 manifest 刷新静默丢掉）：a360 只
        # 手工补了条目、没教本扫描器——刷新即丢。codegraph 平台 bundle 的
        # package.json 在 lib/ 下（node.exe+lib 布局），先 lib 后根兜底
        _v = _pkgver(d)
        if kind == "codegraph" and not _v:
            _v = _pkgver(os.path.join(d, "lib"))
        items.append({
            "kind": kind, "dir": sub + "/", "files": n, "size": sz,
            "version": _v,
            "url": ("https://www.npmjs.com/package/@anthropic-ai/claude-code"
                    if kind == "claude" else
                    "https://www.npmjs.com/package/@colbymchenry/codegraph"),
            "note": ("npm 包整树镜像" if kind == "claude" else
                     "发布机 npm i -g @colbymchenry/codegraph 后跑 "
                     "src/build.py _refresh_offline_codegraph 恢复"
                     "（平台 bundle win32-x64：node.exe+lib 自带运行时）"),
        })
    pd = os.path.join(A, "pydeps")
    if os.path.isdir(pd):
        wheels = sorted(f for f in os.listdir(pd) if f.endswith(".whl"))
        if wheels:
            n, sz = _dirstat(pd)
            items.append({"kind": "pydeps", "dir": "pydeps/", "files": n,
                          "size": sz, "wheels": wheels,
                          "url": "pip download（requirements 见 wheel 名）",
                          "note": "离线 wheel 池，在线安装走 pip"})
    # 文档工具的三项（D07；设计 6.9）：整树目录。版本与在线地址同
    # res_install.ONLINE_DOC 一份，这里不另抄
    try:
        from src.res.res_install import ONLINE_DOC as _odo
    except Exception:
        _odo = {}
    for kind in ("pandoc", "poppler", "libreoffice"):
        d = os.path.join(A, kind)
        if not os.path.isdir(d):
            continue
        n, sz = _dirstat(d)
        spec = _odo.get(kind) or {}
        items.append({
            "kind": kind, "dir": kind + "/", "files": n, "size": sz,
            "package": spec.get("file") or "",
            "url": spec.get("url") or "",
            "note": "文档工具（D07）。跑 tools/fetch_doc_tools.py 恢复；"
                    "在线安装与这里同一个包",
        })
    # a419：丢项告警——新清单比旧清单少的 kind 且本体仍在盘上=扫描器没认出
    # （codegraph 静默丢失实锤），必须大声报出来而不是静默写盘等提交。
    # 有意移出的资源允许从清单消失，名单与理由见 _OFFLINE_RETIRED
    _RETIRED = _OFFLINE_RETIRED
    _mf_path = os.path.join(A, "MANIFEST.json")
    try:
        _old = json.load(open(_mf_path, encoding="utf-8"))
        _old_kinds = {it.get("kind") for it in (_old.get("items") or [])}
        _new_kinds = {it.get("kind") for it in items}
        for _k in sorted(_old_kinds - _new_kinds - _RETIRED):
            print("manifest: ⚠ 旧清单有 %s 条目但本次扫描未产出（本体在盘？"
                  "扫描器不认识该目录）——已保留旧条目防丢" % _k)
            _keep = next(it for it in _old["items"] if it.get("kind") == _k)
            items.append(_keep)
    except Exception:
        pass
    mf = {"updated": time.strftime("%Y-%m-%d %H:%M:%S"), "items": items,
          "note": "资源本体不入 git；本清单入库。新检出机器按各 item 的 "
                  "url/note 恢复 offline_assets/ 后才能打离线包。"}
    path = os.path.join(A, "MANIFEST.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(mf, f, ensure_ascii=False, indent=2)
    print("manifest: %d 项已刷新 → %s（记得提交）" % (len(items), path))
    return path


def offline_main(argv):
    """只打离线资源包，不跑 PyInstaller（用户拍板：命令行 + bat 入口）。

    用法：
      python src/build.py --offline                    打全量
      python src/build.py --offline --preset claude    claude 包
      python src/build.py --offline --preset ext       额外拓展包
      python src/build.py --offline --kinds claude     自定义只打某几项
      python src/build.py --offline --kinds claude,node --out D:\\交付
      python src/build.py --offline --manifest         只刷新 offline_assets/MANIFEST.json

    为什么单独一个入口：完整打包要跑 PyInstaller（几分钟）+ 资源加密 +
    发布 zip，只想补一个资源包时没必要全跑；而且这东西是给「已经发出去的
    工具」补环境用的，与发布包版本不必同步。
    """
    import argparse
    import glob
    # 三档预设（换壳 P4：工具本体已自足，资源包只剩可选集成）：
    #   claude = Claude 生态（CLI + Node + Git）；拓展 = OnlyOffice；full 全量。
    #   要调整分组改这里即可（安装端按 kind 装包，与分组无关）。
    presets = {
        "full":   {"label": "",       "kinds": None,
                   "desc": "全量（含文档工具的三项）"},
        "claude": {"label": "claude", "kinds": ["claude", "node", "git"],
                   "desc": "claude 包（Claude CLI + Node + Git）"},
        "ext":    {"label": "拓展",    "kinds": ["onlyoffice"],
                   "desc": "额外拓展包（OnlyOffice——Word/Excel/PPT 全功能编辑）"},
    }
    ap = argparse.ArgumentParser(
        prog="build.py --offline",
        description="只打离线资源包（.fcpk），不打包 exe")
    ap.add_argument("--offline", action="store_true", help="离线资源包模式")
    ap.add_argument("--preset", default="",
                    choices=sorted(presets),
                    help="三档预设：full 全量 / claude / ext 额外拓展")
    ap.add_argument("--kinds", default="",
                    help="自定义只打这些资源，逗号分隔：node,git,claude,"
                         "codegraph,onlyoffice,pydeps,electron,"
                         "pandoc,poppler,libreoffice；--preset 优先")
    ap.add_argument("--manifest", action="store_true",
                    help="只刷新 offline_assets/MANIFEST.json（资源清单入库用）")
    ap.add_argument("--out", default="",
                    help="额外复制一份到该目录（可选）")
    args = ap.parse_args(argv)

    if getattr(args, "manifest", False):
        _write_offline_manifest()
        return 0
    if args.preset and args.preset != "full":
        pr = presets[args.preset]
        kinds = pr["kinds"]
        tag = pr["label"]
        title = pr["desc"]
    elif args.preset == "full":
        kinds, tag, title = None, "", "全量（含文档工具的三项）"
    else:
        kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
        valid = {"node", "git", "claude", "codegraph",
                 "onlyoffice", "pydeps", "electron",
                 # D07：文档工具的三项（offline_assets/<kind>/ 是解好的目录树）
                 "pandoc", "poppler", "libreoffice"}
        bad = [k for k in kinds if k not in valid]
        if bad:
            print("未知资源：%s（可选：%s）" % (",".join(bad), ",".join(sorted(valid))))
            return 2
        tag = "-".join(kinds)
        title = ",".join(kinds) if kinds else "全量"

    # 全量包与含文档工具三项的包：offline_assets/ 里没解好的自动补（D29）
    _ensure_doc_tools_cached(kinds)
    print("=" * 46)
    print("  离线资源包（%s）" % title)
    print("=" * 46)
    dst = _build_offline_fcpk(kinds, tag=tag)
    if not dst:
        print("[失败] 资源包未产出")
        return 1
    # 清理同名的历史子集包之外不做任何删除——全量包与子集包可以共存
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        tgt = os.path.join(args.out, os.path.basename(dst))
        shutil.copy2(dst, tgt)
        print("已复制到：%s" % tgt)
    print("\n[成功] %s（%.1f MB）"
          % (dst, os.path.getsize(dst) / 1024 / 1024))
    print("把这个文件发给需要的同事，工具里「设置 → 外部依赖安装」选它即可。")
    return 0


if __name__ == "__main__":
    if "--offline" in sys.argv:
        sys.exit(offline_main(sys.argv[1:]))
    if "--publish" in sys.argv:
        # 打包.bat 的第 3 步：发布安装包。不联网、不碰用户目录，只写 dist/releases/
        _publish_setup()
        sys.exit(0)
    build()
