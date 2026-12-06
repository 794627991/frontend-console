# -*- mode: python ; coding: utf-8 -*-


import os, sysconfig
# pywinpty 的 ConPTY 兄弟 exe（winpty-agent.exe / OpenConsole.exe）：运行时 winpty.dll
# 要把它们落盘到临时目录起 agent 进程，PyInstaller 不收集——必须显式 binaries。
# 按当前解释器的 site-packages 定位（打包者环境与使用者环境无关）。
_winpty_dir = os.path.join(sysconfig.get_paths()['purelib'], 'winpty')
_winpty_bins = [
    (os.path.join(_winpty_dir, f), 'winpty')
    for f in ('winpty-agent.exe', 'OpenConsole.exe')
    if os.path.isfile(os.path.join(_winpty_dir, f))
]

a = Analysis(
    # 相对路径（build.py 固定 cwd=项目根调 PyInstaller，与 datas 的相对写法同基准；
    # 原绝对路径指向旧仓名「串口控制台Pro」，仓库改名后靠 cwd 兜底才没炸）
    ['src/main.py'],
    pathex=[],
    binaries=_winpty_bins,
    datas=[('web', 'web'), ('ico', 'ico'), ('vendor', 'vendor'),
            ('README.md', '.')]
           # 内置技能（D12；设计 6.12）：入库，随包。落在 _internal\ 下，升级时
           # 随 backend 整体替换，不碰 data\。用 SPECPATH 而不是相对路径：datas 的
           # 相对路径按 spec 所在目录解析，os.path.isdir 却按当前工作目录——换目录
           # 调 PyInstaller 时会被静默漏掉
           + ([('skills', 'skills')] if os.path.isdir(os.path.join(SPECPATH, 'skills')) else [])
           # HikLink 机器人登录/注册的 marshal 字节码资产（hiklink_bot._his()
           # 按 __file__ 同目录读）——漏打包时同事的 exe 一登录注册就
           # FileNotFoundError，机器人永不启动（2026-09-16 实锤）。
           # 「源文件在才带」：datas 点名的文件不在时 PyInstaller 直接报错、整条
           # 打包链失败。对外发布版本打包时源文件还在（裁的是包：build.py 的
           # _trim_edition_paths 清掉 _internal/src/lanzi）；这里防的是源码树里
           # 没有它的时候 spec 还能用
           + ([('src/lanzi/_hiklink_his.blob', 'src/lanzi')]
              if os.path.isfile(os.path.join(SPECPATH, 'src', 'lanzi', '_hiklink_his.blob')) else [])
           # lanzi 域的数据文件清单（data_files.json：本域落在数据目录根级的小文件名）。
           # 底座 app_state.domain_data_files 导入期按「app_state 同级的 src/<域名>/」读它
           # （sys/cred_mirror 据此定备份名单）——漏打包不报错，只是那些文件名按没有
           # 处理：凭据不进备份、旧数据目录不被认出。同样「源文件在才带」
           + ([('src/lanzi/data_files.json', 'src/lanzi')]
              if os.path.isfile(os.path.join(SPECPATH, 'src', 'lanzi', 'data_files.json')) else []),
    hiddenimports=[
        # ---- v2.3.4 关键修正：excludes 'src' 后 src.* 不在模块图里，原先经
        # src.* 传递引入的第三方库会整批从打包图消失 → 冻结环境 import flask/
        # serial 失败 → 依赖自检误报缺库卡死（用户实锤「首次启动·安装依赖」）。
        # 这里显式列全部运行时第三方。
        # a358：pyelftools（nav_index 是函数内 import——静态分析不可达，
        # exe 版漏打包实锤：跳转的 ELF 符号层整体降级。ctags.exe 走
        # datas vendor ✓ 已带）
        # a407：sqlite3 同病（nav_index/vcs 函数内 import）——exe 版建
        # tags.db 报 No module named 'sqlite3'（6129347 符号库实锤），
        # vcs 的 sqlite 缓存也静默瘸。hook 自动带 _sqlite3.pyd+sqlite3.dll
        'elftools', 'elftools.elf', 'elftools.common',
        'sqlite3',
        'flask', 'serial', 'serial.tools', 'serial.tools.list_ports',
        'websocket',                      # websocket-client（HikLink 机器人 WS；
                                          # hiklink_bot try/except 静默吞缺失，
                                          # 表现=机器人永不运行，用户实锤）。
                                          # harness/devtools_cdp 的 CDP 也用它——对外版同样要带
        'paramiko', 'cryptography', 'nacl',   # SSH 链
        'winpty',                        # 内嵌 Claude 终端（ConPTY）
        'Crypto', 'Crypto.Cipher', 'Crypto.PublicKey', 'Crypto.Util.Padding',
        'Crypto.Util.number', 'Crypto.Cipher.PKCS1_v1_5',  # CAS 登录 RSA 加密
        'Crypto.Cipher.AES', 'Crypto.PublicKey.RSA',
        # v4.1：fcpk 资源包 AES-GCM 走 Crypto.Cipher.AES（上面已列）；
        'Crypto.Hash.HMAC', 'Crypto.Signature.PKCS1_v1_5',            # pycryptodome（代理 CAS + 资源解密）
        'PIL', 'PIL.Image', 'PIL.ImageDraw', 'PIL.ImageFont',
        'PIL.ImageGrab',                 # v3.5.26：snip.py 延迟导入（函数内 import，静态分析收不到——发布版截图 --snip-grab 分支 ImportError 实锤）
        'numpy',                         # proxy_usage 用量统计
        'yaml',                          # 配置解析
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 排除不需要的重依赖：pdfminer/bcrypt/setuptools 是无关间接依赖。
    # 注意：paramiko/cryptography/ssl 已移出 excludes——SSH 集成需要 paramiko，
    # paramiko 依赖 cryptography + ssl。虽增 ~17MB，但 SSH 功能必需。
    # v2.3.1 excludes 'src'：自有模块一律不进 exe 内嵌 PYZ（反解包工具
    # pyinstxtractor+decompyle 可还原 pyc 源码，用户要求 exe 也不可反解）。
    # 自有 pyc 由 tools/encrypt_pkg.py 编译后以 AES 密文外置 _internal/src/，
    # exe 启动时 main.py 顶部内联自举解密后再 import——运行时 FrozenImporter
    # 找不到 src.* 自动回落文件系统加载解密后的平铺 pyc。
    excludes=[
        'pdfminer', 'setuptools',
        'pkg_resources',
        'src',
        # 换壳 P4：旧 pywebview 窗体链已删——这三个包绝不许再被任何
        # import 链拉回来（发布守卫也会反向校验目录不存在）
        'webview', 'pythonnet', 'clr_loader', 'pystray',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='前端控制台',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # 本机无 UPX 二进制，upx=True 实际不生效；关掉避免装了 UPX 的环境把
    # cryptography 的 _rust.pyd 压坏（paramiko/SSH 启动失败的已知先例）。
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['ico/app.ico'],
)

# v2.3.0 onedir 模式（用户定调，治 exe 卡慢根因）：onefile 每次启动解压
# 52MB 到 %TEMP%、静态资源全从 TEMP 读，慢机+杀软扫描下启动/首开文件
# 卡顿数秒（同事机实锤）。onedir 依赖落盘在 exe 旁 _internal/，启动免解压、
# 资源原地读。分发/升级形态随之变为 zip（build.py 打包即发布 zip，
# updater 解压替换整个应用目录并保全 data/）。
#
# 2026-11-27（a704 评审 P2）：datas 里的 ('vendor','vendor') 会整个目录收进包。
# **vendor/luckysheet 已于同日整目录删除**（3.1MB）——Luckysheet 方案在 a290R
# 就撤回了（AMD loader / 全局 $ 冲突），此后一直零引用；用户令「源码树也不要
# 了，我们有更好的」。Excel 预览走 vendor/xlsx-engine 的只读 wasm 引擎，
# 编辑走 OnlyOffice。git 历史里还找得回来（删之前是 tracked 的）。
#
# 下方这条过滤保留为**防线**：将来若有人把 luckysheet 又放回 vendor/，
# 安装包也不会带。datas 条目是 (name, path, typecode)，name 才是包内路径；
# 分隔符统一成 '/' 再比较（Windows 上两种都可能出现）。
def _is_luckysheet(entry):
    name = str(entry[0] if entry else '').replace('\\', '/').lower()
    return name == 'vendor/luckysheet' or name.startswith('vendor/luckysheet/')

a.datas = [d for d in a.datas if not _is_luckysheet(d)]

# 文档运行时（D08；设计 6.8.1）：由用户跑 tools/build_docenv.py 制作、不入库——
# 没做就不收，那份安装包里就没有文档运行时，页面顶部的红条会提示（D09）。
#
# **不放进上面的 Analysis(datas=…)，分析完之后再追加**（2026-11-30 自审 G-0）：
# datas 里带 MZ 头的文件（python.exe、*.pyd、*.dll）会被 PyInstaller 改判成二进制
# 并做依赖分析，依赖按文件名平铺到 _internal\ 顶层；docenv 的条目排在主程序自己
# 的运行库之前，python312.dll、libssl-3.dll、sqlite3.dll 这几份很可能是
# 3.12.10 的而不是主程序的，最坏情况安装版里 HTTPS、sqlite、ctypes 起不来。
# 追加到 a.datas 只是原样拷贝到 docenv\ 下，不做依赖分析。
# 跳过连接点与符号链接（不跟着链接去收别处的东西），也不收字节码缓存。
_docenv = os.path.join(SPECPATH, 'docenv')
if os.path.isdir(_docenv):
    for _root, _dirs, _files in os.walk(_docenv):
        _dirs[:] = sorted(d for d in _dirs
                          if not (os.stat(os.path.join(_root, d)).st_file_attributes & 0x400)
                          # 瘦身（2026-12-01）：库自带的测试套件（numpy/pandas/matplotlib
                          # 的 tests 合计 ~64M）运行时从不 import，删掉零风险。__pycache__
                          # 本就不该进包（写盘时已排除，这里再兜一层）。
                          and d not in ('tests', '__pycache__'))
        for _name in sorted(_files):
            _full = os.path.join(_root, _name)
            if os.stat(_full).st_file_attributes & 0x400 or _name.endswith(('.pyc', '.pyo')):
                continue
            # 类型存根（*.pyi，3.5M）：只给编辑器和类型检查用，运行时不需要
            if _name.endswith('.pyi'):
                continue
            a.datas.append((os.path.join('docenv', os.path.relpath(_full, _docenv)), _full, 'DATA'))

# 随安装包自带的运行时（runtime\node：Node.js / npm，2026-12-05 用户令「安装包里自带
# npm」）：打包前 tools/fetch_runtime.py 备好、不入库。与 docenv 同一个道理——node.exe、
# *.dll 带 MZ 头，必须分析完再追加，否则 node.exe 的依赖会被平铺到 _internal\ 顶层。
# 不收中断残留（node.new-* / node.old-*）与完成记录；运行时目录在不在由发布守卫把关。
_runtime = os.path.join(SPECPATH, 'runtime')
if os.path.isdir(_runtime):
    for _root, _dirs, _files in os.walk(_runtime):
        _dirs[:] = sorted(d for d in _dirs
                          if not (os.stat(os.path.join(_root, d)).st_file_attributes & 0x400)
                          and not d.startswith('node.new-') and not d.startswith('node.old-')
                          and d != '__pycache__')
        for _name in sorted(_files):
            _full = os.path.join(_root, _name)
            if os.stat(_full).st_file_attributes & 0x400 or _name.endswith(('.pyc', '.pyo')):
                continue
            if _name == '.node_meta.json':
                continue
            a.datas.append((os.path.join('runtime', os.path.relpath(_full, _runtime)), _full, 'DATA'))

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='前端控制台',
)
