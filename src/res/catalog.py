# -*- coding: utf-8 -*-
"""外部依赖的唯一清单（用户令「一定要尽可能小白」）。

这个工具用到的每一样外部东西都在 ITEMS 里登记一次：是什么、怎么来、放在哪、
多大、怎么验证完整。别处（探测清单、在线安装、离线包、打包前备齐、状态中心）
一律从这里派生，不许再各写一份版本号和地址——版本号散多处的话改一处漏三处。

口径（用户令）：
  - 所有资源**首启自动装**，用户不用点任何东西（source=download 与随包的项）。
  - 安装包里**只自带 Node.js / npm**（source=bundled，进 _internal\\runtime\\）；
    文档运行时（docenv）另有自己的随包通道，不在这张表的下载规格里。
  - 尽可能**装进工具目录**：下载来的都解压进 工具目录\\offline_runtime\\<dir>，
    不写注册表、不改用户的 PATH、不要管理员权限；卸载时随用户数据一起保留
    （installer.nsh 保的就是这个目录）。唯一例外是 OnlyOffice——它是系统级服务。
  - 每个下载项必须有**官方校验值**（下载后逐字节比对，不对就丢弃）和**国内可达的
    镜像**（守卫 tests/test_catalog.py）。

这个模块只有常量和纯函数：只 import 标准库的 os，不 import app_state（导入期有
启动期逻辑）、不读环境变量、不碰文件系统。路径都由调用方给根目录（见
installed_dir / bundled_dir）。tools/ 下的打包脚本与 worker 进程都能直接导入它。

source 的含义：
  bundled  随安装包自带，首启只验证不下载（源码形态没有内置的，走在线下载）
  download 首启在线下载、解压进工具目录
  dev      只在源码形态有意义（起壳用的 Electron、当前 Python 环境的依赖）
  optional 可选，不自动装（需要提权或装进系统的东西）

自动准备的顺序见 AUTO_ORDER：先让 AI 能用（Claude CLI、Git），再是代码图引擎，
最后是最慢的 LibreOffice。
"""

import os

# ---------------------------------------------------------------- 下载项

# 解包方式
UNPACK_ZIP = "zip"        # Python zipfile 直接解
UNPACK_TGZ = "tgz"        # npm 平台包：tarfile 解（去掉顶层的 package/）
UNPACK_7Z_SFX = "7z-sfx"  # 7-Zip 自解压包："<包> -y -o<目录>" 静默解压（Git 免安装版）
UNPACK_MSI = "msi"        # Windows 安装包用管理镜像方式解包（不装进系统、不提权）

ITEMS = (
    {
        "kind": "node", "name": "Node.js / npm",
        "source": "bundled",
        "dir": "node", "entry": "node.exe",
        # npm 在 node_modules\npm\bin；node.exe 所在目录就够（npm.cmd 在根下）
        "path_front": (".",), "path_back": (),
        "version": "24.19.0",
        "file": "node-v24.19.0-win-x64.zip",
        "size": 37304352,
        "unpack": UNPACK_ZIP, "strip": 1,
        "sha256": "57f71ab3652e797d84acddc79c81cc9ff1c6ddb2a1974cdb83f00fee9bff4c73",
        "channel": "node_bin", "rel": "v24.19.0/node-v24.19.0-win-x64.zip",
        "effect": "代码图引擎与部分文档生成要走 npm；AI 会话里跑 node 不可用",
        "auto": 1,
    },
    {
        "kind": "claude", "name": "Claude Code CLI",
        "source": "download",
        "dir": "claude", "entry": "claude.exe",
        # 离线资源包里的 claude-code 是 npm 的安装布局（可执行文件在 bin\\ 下）；两种布局
        # 都认，平台包的根下那个优先
        "entry_alt": (os.path.join("bin", "claude.exe"),),
        "path_front": (".",), "path_back": (),
        # 官方平台包 @anthropic-ai/claude-code-win32-x64：一个自带运行时的 claude.exe，
        # 不依赖 npm / Node。校验值取自官方 registry 元数据的 dist.integrity（sha512），
        # 与国内各镜像逐字节一致（实测）
        "version": "2.1.337",
        "file": "claude-code-win32-x64-2.1.337.tgz",
        "size": 172577163,
        "unpack": UNPACK_TGZ, "strip": 1,
        "sha512": "50be88f4bd3ab5db480748542c54c98eacc4d0932dbe2d37b0d6f42952938aa3"
                  "bf52b44a56c0e55048d20d943563993de39f62ef85761a95e8f55b4c6440286b",
        "channel": "npm",
        "rel": "@anthropic-ai/claude-code-win32-x64/-/claude-code-win32-x64-2.1.337.tgz",
        "effect": "AI 会话起不来",
        "auto": 2,
    },
    {
        "kind": "git", "name": "Git",
        "source": "download",
        # PortableGit：完整的 Git Bash（bash / ssh 都有），解压即用。cmd\git.exe 是入口；
        # bin\bash.exe 给 AI 会话的 shell 用。mingw64\bin 与 usr\bin 里有一批与 Windows
        # 同名的小工具（find / sort / echo），只能追加到 PATH 末尾，不能前置
        "dir": "git", "entry": os.path.join("cmd", "git.exe"),
        "path_front": ("cmd", "bin"), "path_back": ("mingw64/bin", "usr/bin"),
        # 校验值取自 GitHub Release 的官方记录（资产 digest），淘宝与华为云镜像逐字节一致
        "version": "2.55.0.5",
        "file": "PortableGit-2.55.0.5-64-bit.7z.exe",
        "size": 58960208,
        "unpack": UNPACK_7Z_SFX, "strip": 0,
        "sha256": "5aa8a20f6e9abb2c755f0e73c91c687701a46b309ad84a0ca6509380fa4ae290",
        "channel": "git_bin", "rel": "v2.55.0.windows.5/PortableGit-2.55.0.5-64-bit.7z.exe",
        # 兜底：PortableGit 是自解压包，解它要运行那个 exe；万一走不通（被安全策略拦下、
        # 自解压参数不认），换 MinGit——普通 zip，纯解压、不运行任何东西，git 命令一样
        # 可用，只是没有完整的 Git Bash。校验值同样取自官方发布记录
        "fallback": {
            "file": "MinGit-2.55.0.5-64-bit.zip",
            "size": 38989688,
            "unpack": UNPACK_ZIP, "strip": 0,
            "sha256": "56d7b226b7693196cfc71fef26568f536c4a021ab6c37ff2db4287bed908e96e",
            "channel": "git_bin", "rel": "v2.55.0.windows.5/MinGit-2.55.0.5-64-bit.zip",
        },
        "effect": "版本管理面板不可用；AI 会话里跑不了 git 命令、没有 bash",
        "auto": 3,
    },
    {
        "kind": "codegraph", "name": "Claude 代码图引擎（codegraph）",
        "source": "download",
        # 官方平台包 @colbymchenry/codegraph-win32-x64：自带 node.exe，不依赖 npm
        "dir": "codegraph", "entry": "node.exe",
        "path_front": (), "path_back": (),
        "version": "1.6.7",
        "file": "codegraph-win32-x64-1.6.7.tgz",
        "size": 56216613,
        "unpack": UNPACK_TGZ, "strip": 1,
        "sha512": "dec26883a807e839ff69080ae85bacee96c7d2bf3e8c60b32088e98910f24d66"
                  "45b38089d0c5ffcc3f4b4b77e6cc0dab4f273851fae8a6f487088576d1d3c75b",
        "channel": "npm",
        "rel": "@colbymchenry/codegraph-win32-x64/-/codegraph-win32-x64-1.6.7.tgz",
        "effect": "AI 查不了代码图",
        "auto": 4,
    },
    {
        "kind": "pandoc", "name": "Pandoc",
        "source": "download", "group": "doc",
        "dir": "pandoc", "entry": "pandoc.exe",
        "path_front": (".",), "path_back": (),
        "version": "3.13",
        "file": "pandoc-3.13-windows-x86_64.zip",
        "unpack": UNPACK_ZIP,
        "sha256": "23e1f2e978a3df80db8bf65c9c59534f41a23140480cfb4f783a882ab7dc6a4e",
        "min_size": 20971520,
        "channel": "github_rel", "rel": "jgm/pandoc/releases/download/3.13/pandoc-3.13-windows-x86_64.zip",
        "effect": "Word 内容提取的 Pandoc 路线不可用；面板的 read_document 不受影响",
        "auto": 5,
    },
    {
        "kind": "poppler", "name": "Poppler",
        "source": "download", "group": "doc",
        "dir": "poppler", "entry": os.path.join("library", "bin", "pdftoppm.exe"),
        "path_front": (os.path.join("library", "bin"),), "path_back": (),
        "version": "26.09.0",
        "file": "Release-26.09.0-0.zip",
        "unpack": UNPACK_ZIP,
        "sha256": "7a6f256a0ddf7536182246a5733331bf4677cbcc34f4663774947ad34556c8d0",
        "min_size": 20971520,
        "channel": "github_rel",
        "rel": "oschwartz10612/poppler-windows/releases/download/v26.09.0-0/Release-26.09.0-0.zip",
        "effect": "pdf2image、pdftoppm 这条路线不可用（预置的 PyMuPDF 仍能把 PDF 页转成图片）",
        "auto": 6,
    },
    {
        "kind": "libreoffice", "name": "LibreOffice",
        "source": "download", "group": "doc",
        "dir": "libreoffice", "entry": os.path.join("program", "soffice.exe"),
        # program 目录故意不进 PATH（doc_tools.path_dirs 的口径）
        "path_front": (), "path_back": (),
        "version": "26.8.3",
        "file": "LibreOffice_26.8.3_Win_x86-64.msi",
        "unpack": UNPACK_MSI,
        "sha256": "0e6918c273eabbdbbd800ee0dacbbf130a14c13c2e4cec861b06dd59e015bf94",
        "min_size": 104857600,
        "channel": "libreoffice", "rel": "stable/26.8.3/win/x86_64/LibreOffice_26.8.3_Win_x86-64.msi",
        "ttl": 600,
        # 解包后要把这个子目录里的 DLL 放进那个子目录（res_boot.applocal_crt）：管理镜像
        # 解包只铺文件，安装包自带的 VC++ 运行库落在 System64\，而 Windows 找 DLL 只看
        # 程序自己的目录和系统目录。System\ 是 32 位的那一套，与 64 位的同名，放不进
        # 同一个目录，不搬
        "applocal": ("System64", "program"),
        "effect": "表格公式重算、文档转 PDF、旧格式转换不可用",
        "auto": 7,
    },

    # ---- 只在源码形态有意义的
    {
        "kind": "electron", "name": "Electron 运行时（源码形态）",
        "source": "dev",
        "dir": "electron", "entry": "electron.exe",
        "effect": "源码形态离线起不了壳（run.bat 要走 npm）",
    },
    {
        "kind": "pydeps", "name": "工具 Python 依赖",
        "source": "dev",
        "effect": "源码形态下工具起不来或缺功能",
    },
    {
        # 随安装包的 docenv 目录走（app_state.DOCENV_DIR），不在 runtime\ 下
        "kind": "docenv", "name": "文档运行时（Python、依赖库、文档生成库）",
        "source": "bundled", "group": "doc",
        "dir": "python", "entry": "fc-python.exe", "bundled_in": "docenv",
        "ttl": 300,
        "effect": "所有文档技能都不可用",
    },
    {
        "kind": "qpdf", "name": "qpdf",
        "source": "bundled", "group": "doc",
        "dir": "qpdf", "entry": "qpdf.exe", "bundled_in": "docenv",
        "effect": "PDF 的拆分、合并、加密、修复不可用",
    },

    # ---- 可选，不自动装
    {
        "kind": "onlyoffice", "name": "OnlyOffice 全功能编辑",
        "source": "optional",
        "effect": "Word / Excel / PPT 的在线编辑不可用（预览不受影响）",
    },
)


# 自动准备的顺序：先让 AI 能用，最慢的放最后。值是 ITEMS 里的 auto 序号
AUTO_ORDER = ("node", "claude", "git", "codegraph", "pandoc", "poppler", "libreoffice")

# 源码形态额外自动做的（安装包里已经自带、或安装包形态根本不需要）。不含 Electron：
# 它是源码形态起壳用的，壳没起来后端根本不在跑，后端的自动准备管不到它（run.bat 自己管）
DEV_EXTRA = ("pydeps", "docenv", "qpdf")

# 离线资源包里会带的（顺序 = 先决条件在前；旧包的兼容路径，安装包形态不走它）
OFFLINE_ORDER = ("node", "electron", "git", "claude", "codegraph", "onlyoffice", "pydeps",
                 "pandoc", "poppler", "libreoffice")

# 需要解包落位的文档工具（资源包里带这三项；另有随包的文档运行时）
DOC_TOOLS = ("pandoc", "poppler", "libreoffice")

# 在线通道根本装不了的（无稳定直链 / 必须提权）：只能离线包或手动
ONLINE_UNSUPPORTED = frozenset(("bili", "onlyoffice"))

# 各镜像通道的官方根（没登记的通道不许在清单里用）
OFFICIAL_ROOT = {
    "node_bin": "https://nodejs.org/dist",
    "npm": "https://registry.npmjs.org",
    "git_bin": "https://github.com/git-for-windows/git/releases/download",
    "github_rel": "https://github.com",
    "libreoffice": "https://download.documentfoundation.org/libreoffice",
}

# 每个下载项「已知国内可达」的通道（逐个实测过：对真实包文件发 Range 请求
# 拿到 206 且总长与 size 一致）。守卫要求每个下载项至少登记一个；镜像表（mirrors.py）
# 里对应的通道根必须在这个清单里。GitHub 官方直连在这台机器上时通时断（实测被重置），
# 所以 github_rel 的项靠加速站兜底——加速站随时间变，登记的是「通道」不是具体域名
MIRROR_OK = {
    "node": ("npmmirror", "huawei", "aliyun", "tencent"),
    "git": ("npmmirror", "huawei"),
    "claude": ("npmmirror", "tencent", "huawei"),
    "codegraph": ("npmmirror", "tencent", "huawei"),
    # 这两个官方只发在 GitHub 上，国内各家镜像站都没有（逐个试过腾讯云 /
    # 华为云 / 阿里云 / npmmirror / 南京大学 / 上交 / 浙大——华为云返回的是 200 的空页面，
    # 不是包）。能用的只有 GitHub 加速站，靠登记的 sha256 把关
    "pandoc": ("ghproxy",),
    "poppler": ("ghproxy",),
    "libreoffice": ("tencent",),
}


# ---------------------------------------------------------------- 纯函数

_BY_KIND = {it["kind"]: it for it in ITEMS}


def items():
    """全部条目（清单顺序的元组；每项是原 dict，别改）。"""
    return ITEMS


def kinds():
    return tuple(it["kind"] for it in ITEMS)


def get(kind):
    """取一条；没登记返回 None（调用方自己降级，不抛）。"""
    return _BY_KIND.get(kind)


def name(kind):
    it = _BY_KIND.get(kind)
    return it["name"] if it else str(kind)


def download_items():
    """有下载规格的条目（随包的 Node 也算：源码形态没有内置时要下载）。"""
    return tuple(it for it in ITEMS if it.get("file"))


def _resolve(x):
    """x 是 kind（字符串）或清单里的一条下载规格（主规格 / fallback 规格）。"""
    return _BY_KIND.get(x) if isinstance(x, str) else (x or {})


def specs(kind):
    """一项的下载规格，按尝试顺序：(主规格, 兜底规格…)。只读，别改。"""
    it = _BY_KIND.get(kind) or {}
    if not it.get("file"):
        return ()
    return (it,) + ((it["fallback"],) if it.get("fallback") else ())


def official_url(x):
    """一项（或一条规格）的官方地址（清单里拼，不联网）。没有下载规格返回空串。"""
    it = _resolve(x)
    if not it.get("channel") or not it.get("rel"):
        return ""
    return "%s/%s" % (OFFICIAL_ROOT[it["channel"]], it["rel"])


def hash_spec(x):
    """(算法, 十六进制校验值)；没登记返回 ("", "")。"""
    it = _resolve(x)
    for alg in ("sha256", "sha512"):
        if it.get(alg):
            return alg, it[alg].lower()
    return "", ""


def min_size(x):
    """下载完至少要有多少字节才算完整包（登记了 size 的按 size，否则按 min_size）。"""
    it = _resolve(x)
    return int(it.get("size") or it.get("min_size") or 0)


def auto_order(frozen=None):
    """首启自动准备的顺序。

    frozen=None：按当前进程是不是安装包形态判断（getattr(sys, "frozen")）。
    安装包形态 = AUTO_ORDER（随包的只验证，其余下载）；源码形态再加 DEV_EXTRA
    （当前 Python 环境的依赖、文档运行时的制作）。"""
    import sys
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    if is_frozen:
        return AUTO_ORDER
    return AUTO_ORDER + DEV_EXTRA


def is_auto(kind, frozen=None):
    return kind in auto_order(frozen)


def installed_dir(kind, app_dir):
    """下载落位的目录：工具目录\\offline_runtime\\<dir>。"""
    return os.path.join(app_dir, "offline_runtime", _dir_of(kind))


def bundled_dir(kind, res_dir):
    """随安装包自带的目录：_internal\\runtime\\<dir>（docenv 那两项在 _internal\\docenv 下）。"""
    it = _BY_KIND.get(kind) or {}
    if it.get("bundled_in") == "docenv":
        return os.path.join(res_dir, "docenv", it["dir"])
    return os.path.join(res_dir, "runtime", it["dir"])


def entry_path(kind, home):
    """落位目录 home 下的入口文件完整路径（首选布局那一个）。"""
    return os.path.join(home, _BY_KIND[kind]["entry"])


def entries(kind):
    """一项落位后入口文件的候选（相对落位目录），按优先序。"""
    it = _BY_KIND.get(kind) or {}
    return ((it["entry"],) + tuple(it.get("entry_alt", ()))) if it.get("entry") else ()


def entry_in(kind, home):
    """落位目录 home 下实际存在的那个入口（候选按序找）；都没有返回空串。"""
    for e in entries(kind):
        p = os.path.join(home, e)
        if os.path.isfile(p):
            return p
    return ""


def path_dirs(kind, home):
    """一项落位在 home 时，(要前置进 PATH 的目录, 要追加到末尾的目录)。只算路径、
    不看存在不存在——调用方按「目录在才加」过滤。"""
    it = _BY_KIND.get(kind) or {}
    # normpath：子目录写成 "mingw64/bin" 这种带斜杠的，拼出来也得是本平台的分隔符
    return (tuple(os.path.normpath(os.path.join(home, d)) for d in it.get("path_front", ()) if d),
            tuple(os.path.normpath(os.path.join(home, d)) for d in it.get("path_back", ()) if d))


def applocal(kind):
    """一项解包后要「从哪个子目录搬进哪个子目录」的 DLL：(源目录, 目标目录)，都相对
    落位目录；没登记返回 None。"""
    return (_BY_KIND.get(kind) or {}).get("applocal")


def _dir_of(kind):
    return (_BY_KIND.get(kind) or {}).get("dir", kind)


def verify_bytes(x, data):
    """按登记的算法校验一段字节（给测试与小包用；大文件走流式的哈希）。"""
    import hashlib
    alg, want = hash_spec(x)
    if not alg:
        return False
    return hashlib.new(alg, data).hexdigest() == want


def manifest_item(kind):
    """给探测清单（res_boot.MANIFEST）用的一项。

    version = 清单登记的版本（有下载规格的才有）：界面拿它和已装版本比，判断
    这一项有没有可升级的新版本——升级一律升到登记版本（用户拍板「统一升到登记版本」），
    不从外网挑最新版。"""
    it = _BY_KIND[kind]
    out = {"kind": kind, "name": it["name"], "hard": False, "fix": fix_text(kind)}
    for k in ("group", "effect", "ttl"):
        if it.get(k) is not None and k in it:
            out[k] = it[k]
    if it.get("version"):
        out["version"] = str(it["version"])
    return out


def fix_text(kind):
    """资源状态里「怎么弄」的一句话。"""
    src = _BY_KIND[kind]["source"]
    if kind == "onlyoffice":
        return "可选项，不自动装：装进系统、需要管理员确认（约 10 分钟）"
    if src == "bundled":
        return "随安装包自带"
    if src == "dev":
        return "源码形态：离线资源包或在线安装"
    return "首次打开时自动下载免安装版、解压进工具目录（不需要管理员权限）"


def effect_text(kind):
    return (_BY_KIND.get(kind) or {}).get("effect", "")
