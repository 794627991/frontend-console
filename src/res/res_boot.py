# -*- coding: utf-8 -*-
"""离线资源探测。

安装包自足：Python 运行时随 PyInstaller、Chromium 随 Electron，全部资源
均为可选。本模块只服务可选外部集成的状态探测与离线包清单：Node/npm、Git、
Claude Code CLI、OnlyOffice、pydeps、codegraph，以及 bili 存量探测。前端设置页「外部依赖
安装」与 /api/resources/status 读这里。

纯探测逻辑不碰 UI，可单测。
"""
import json
import logging
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time

from src import app_state as _st
from src.core import capability as _cap
from . import catalog as _catalog
from . import res_runtime as _rt

log = logging.getLogger(__name__)

# 统一资源清单：从依赖清单（catalog，唯一真源）派生——后端探测、前端呈现、离线包表
# 三者同口径。每项的显示名、怎么弄、缺了影响什么都在 catalog 里写一次。
# 顺序照旧（前端设置页与离线资源包按这个序）。几个条目的来历：
#   pydeps / onlyoffice / codegraph：工具自身依赖、可选的全功能编辑、代码图引擎；
#   electron：只有**源码形态**离线起壳用（正式包与调试包的壳由安装包自带）；
#   文档五项：group="doc" 让前端归到「文档工具」小标题下，MCP 的 doc_tools_status
#   也按它筛；effect 写清缺了影响什么，probe_all 把它并进 detail。
_MANIFEST_ORDER = ("node", "git", "claude", "pydeps", "onlyoffice", "codegraph", "electron",
                   "docenv", "qpdf", "pandoc", "poppler", "libreoffice")
MANIFEST = [_catalog.manifest_item(k) for k in _MANIFEST_ORDER]
# 资源包里的三项；docenv 与 qpdf 随安装包，不在这里
DOC_PKG_KINDS = ("pandoc", "poppler", "libreoffice")


def app_dir():
    """工具根目录（frozen=exe 所在目录；源码=项目根）。
    与 claude_setup._app_dir 同口径，但本模块必须在 server 未起来时也能用，
    所以不 import 那个模块（避免拉进 flask 依赖链）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def prepend_runtime_paths(env=None):
    """把工具目录里的运行时目录（随包的 Node、自动装进来的 Git / Claude CLI …）按清单
    前置进一份 PATH；env 省略就是本进程的。见 res_runtime.prepend。
    worker 进程里别处（doc 域给 AI 会话拼环境时）经本模块拿它——那条跨进程的直接
    依赖早就登记在 tests/helpers/role_behavior.py 的 REG 里，不另开一条。"""
    return _rt.prepend(env)


# --------------------------------------------------------------------- 探测

def _which(name):
    return shutil.which(name) or ""


def probe_node():
    # 工具目录里的优先（随包的、或首启自动装进 offline_runtime 的），其次系统 PATH 里的。
    # npm 与 node.exe 同目录——不靠 PATH：测试进程与刚装完的那一刻，PATH 可能还没前置
    node = _rt.entry("node") or _which("node.exe") or _which("node")
    npm = ""
    if node:
        beside = os.path.join(os.path.dirname(node), "npm.cmd")
        npm = beside if os.path.isfile(beside) else (_which("npm.cmd") or _which("npm"))
    if node and npm:
        # 三态：跑通了没输出 / 非零退出 = 坏了（被安全软件换成空壳、同目录
        # DLL 被抽走的 Node 不能永远算「已就绪」没人修），起不来或超时 =
        # 没结论（不误伤刚装好被杀毒首扫的那一下）
        return _cli_ver([node, "--version"], "node")
    return "missing", "", "" if not node else "缺 npm"


def probe_git():
    g = _rt.entry("git") or _which("git.exe") or _which("git")
    if g:
        return _cli_ver([g, "--version"], "git")      # 三态，同 probe_node
    return "missing", "", ""


def probe_claude():
    cc = _cap.lookup("harness", "claude_conn")     # harness 域不在 = 没装 Claude CLI
    if cc is None:
        return "missing", "", ""
    try:
        exe, _shim = cc._resolve_claude_exe()
        # 能解析到路径 ≠ 能跑：npm update 中途失败会把包写成半成品（入口被
        # 删/替换中），_resolve 仍能命中缓存里的旧路径，装完照报成功、CLI
        # 实际不可用——要求 --version 真有输出才算 ok。
        # 超时/起不来 ≠ 缺安装：杀毒首扫新 exe、慢盘上 --version 常超 8s，
        # 判 missing 会把刚装好的 CLI 报成安装失败。超时给 30s 并判 unknown。
        try:
            ver = _run_ver([exe, "--version"], timeout=30, strict=True)
        except _VerUnknown as e:
            return "unknown", "", "claude 存在但 --version 探测超时/起不来: %s" % e
        if not (ver or "").strip():
            return "missing", "", "claude 可执行文件存在但无法运行（可能安装不完整）"
        return "ok", ver, ""
    except Exception:
        return "missing", "", ""


def probe_onlyoffice():
    """OnlyOffice DS 探测：80 口 healthcheck（服务在装好的机器常驻）。
    DS 是 Windows 服务，装了即监听 80——比查目录/注册表可靠。
    性能：urllib 对 "localhost" 先试 ::1 再试 127.0.0.1，每个地址族各吃满
    2s 超时——未装 DS 的机器白等 4s。先 socket 直连 127.0.0.1:80 快速判
    端口（未监听=立即 ECONNREFUSED），端口通了才发 HTTP。"""
    import socket
    try:
        _s = socket.create_connection(("127.0.0.1", 80), timeout=0.6)
        _s.close()
    except Exception:
        return "missing", "", ""
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1/healthcheck", timeout=2) as r:
            if r.status == 200:
                return "ok", "Document Server", ""
    except Exception:
        pass
    return "missing", "", ""


def probe_pydeps():
    """工具自身 pip 依赖：只测发布包里也可能缺的那几个（exe 分发恒 ok）。
    pycryptodome（Crypto）必须测——fcpk 资源包解密真依赖，缺了资源包
    功能 503；不测的话状态恒绿、在线装 pydeps 也不会补它。"""
    need = [("paramiko", "SSH"), ("winpty", "内嵌终端"),
            ("Crypto", "资源包功能")]
    miss = []
    for mod, _desc in need:
        try:
            __import__(mod)
        except ImportError:
            miss.append(mod)
    if miss:
        return "missing", "", "缺 " + "/".join(miss)
    return "ok", "", ""


def bili_ok(base=None):
    """billion-context 内置运行时是否完整（res_install / res_boot.probe_bili /
    proxy._detect_bili_cmd 三处共用的统一判据）。

    base 是 `offline_runtime` 目录（marker `.biliok` 就在它下面，树在
    `bili/`）。判据只留这一份，任何一处改判据都会分裂成
    「面板说装好了、代理说没装」。本模块只依赖标准库，两侧都已 import 它，
    放这里零新增依赖。
    """
    if base is None:
        base = os.path.join(app_dir(), "offline_runtime")
    cur = os.path.join(base, "bili")
    return (os.path.isfile(os.path.join(base, ".biliok"))
            and os.path.isfile(os.path.join(cur, "node.exe"))
            and os.path.isfile(os.path.join(cur, "node_modules",
                                            "billion-context", "dist",
                                            "index.js")))


def probe_bili():
    """billion-context 引擎探测（判据即 bili_ok）。"""
    if bili_ok():
        return "ok", "", ""
    return "missing", "", ""


def probe_electron():
    """Electron 运行时：四种落位任一命中即 ok——
    ① offline_runtime/electron/electron.exe（资源包装出）
    ② electron/node_modules/electron/dist/electron.exe（npm install 装出）
    ③ electron-shell/dist/electron.exe（调试包 zip 扁平整：_publish_debug
       按 relpath(app_dir) 剥掉内层目录，exe 与壳同级 = 安装形态）
    ④ ../electron-shell/dist/electron.exe（dist 树嵌套形）。
    ③④ 漏哪个都会让对应形态误报「缺少 Electron 运行时」。
    正常发布（Setup.exe）自带，恒不需要本项。"""
    for p in (
        os.path.join(app_dir(), "offline_runtime", "electron", "electron.exe"),
        os.path.join(app_dir(), "electron", "node_modules", "electron",
                     "dist", "electron.exe"),
        os.path.join(app_dir(), "electron-shell", "dist", "electron.exe"),
        os.path.join(app_dir(), "..", "electron-shell", "dist",
                     "electron.exe"),
    ):
        if os.path.isfile(p):
            return "ok", "", ""
    return "missing", "", "源码形态离线起壳需要（正式包与调试包都由安装包自带壳，不需要）"


def _electron_needed():
    """Electron 运行时这一项要不要列。

    **只有源码形态需要**（用户更正后口径）：调试包与正式包是同一个
    electron-builder 安装包，壳（Electron 运行时）由安装包自带——debug 只是
    后端 `_internal\\src\\` 换成明文源码，壳一模一样。所以 `install_mode()`
    是 "debug" 或 "setup" 都不需要这项（列出来会在发布版里拉响「缺失」红条
    误导用户）；只有 "dev"（源码 run.bat 起壳，
    要 electron\\node_modules\\electron\\dist）需要。"""
    # lookup 而不是 require：本函数在 probe_all 的主循环里、不在单项探测的 try 内，
    # require 会让 sys 域缺席时的整轮探测直接抛错。判不出安装形态时按「需要」列
    # 出来——宁可多列一项，不能漏掉源码形态的真实缺失
    upd = _cap.lookup("sys", "updater")
    if upd is None:
        return True
    return upd.install_mode() == "dev"


_PROBES = {"electron": probe_electron,
           "node": probe_node, "git": probe_git, "claude": probe_claude,
           "onlyoffice": probe_onlyoffice,
           "pydeps": probe_pydeps, "bili": probe_bili}

def _probe_codegraph():
    _ncg = _cap.lookup("editor", "nav_codegraph")
    if _ncg and _ncg.available():       # editor 域不在：codegraph 的探测与注册都归它，按未装报
        _v = ""
        try:
            # 版本路径抄 res_install._ver 惯例：dirname(exe)/lib/package.json
            # （往上再找会 404，bundle 形态下没有可用的上级目录）
            import json as _j
            _exe = _ncg._cg_exe() or ""
            with open(os.path.join(os.path.dirname(_exe),
                "lib", "package.json"), encoding="utf-8") as _f:
                _v = _j.load(_f).get("version", "") or ""
        except Exception:
            _v = ""
        return ("ok", _v, ("codegraph " + _v) if _v else "codegraph 已安装")
    return ("missing", "", "")
    # 契约：missing 态 detail/ver 留空——fix 指引文案由 MANIFEST.fix 渲染
    # （settings.js:867 非 ok 态 detail||fix 即命中）

_PROBES["codegraph"] = _probe_codegraph   # 返回三元组 (state, ver, detail)


def _run_ver(argv, timeout=8, strict=False, use_stderr=False):
    """跑一次 --version 取版本串。超时/失败返回空（探测失败≠缺失）。

    strict=True 时，超时/进程起不来抛 _VerUnknown（「没跑出结论」），
    而「跑通了但没输出」仍返回 ""（那是确定异常）。install 侧靠这个区分
    避免把慢机上的好安装误报成失败。
    use_stderr=True 时标准输出为空就改读标准错误（pdftoppm -v 写在 stderr）。
    """
    try:
        r = subprocess.run(argv, capture_output=True, text=True,
                           timeout=timeout, encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or "").strip().splitlines()
        if not out and use_stderr:
            out = (r.stderr or "").strip().splitlines()
        if not out:
            return ""
        # "git version 2.55.0.windows.5" → 2.55.0.5；node 的输出带 v 前缀，同样剥掉取数字段
        return _parse_ver(out[0])
    except Exception as e:
        if strict:
            raise _VerUnknown("%s: %s" % (type(e).__name__, e))
        return ""


class _VerUnknown(Exception):
    """--version 探测**没跑出结论**（超时/进程起不来），区别于「跑通了但没输出」。

    install 侧不能把探测空结果一律当 missing——企业杀毒首扫新解压的
    claude.exe、慢盘上 --version 超时（超过 8s）时，刚装好的 CLI 会被报
    「npm 装完但 claude 不可用」。三态区分（ok / missing / unknown）靠它。
    """


# --------------------------------------------------------------------- 文档工具
# 没装齐时用户必须能知道哪些功能用不了。路径全部取自 doc_tools.tool_paths
# （同一份），环境注入（build_env）也用它——探测说「在」的东西，AI 的 PATH
# 里就一定有。

# docenv 探针：一个子进程把 26 个库全部导入一遍，输出 JSON。
# importlib.import_module 而不是 import：模块名是数据，不能拼进源码。
# 只 import matplotlib 本体、不 import pyplot：pyplot 会建字体缓存（写用户
# 目录），探测不该有副作用。
# bad 的每一项记 [模块名, 异常类名, 异常消息]：只记模块名的话，缺库、
# DLL 加载失败、被安全软件拦掉在设置页上全写成「缺 Python 库」，
# 用户照着去重装也没用。
_DOCENV_PROBE = (
    "import importlib, json, sys\n"
    "bad = []\n"
    "for m in %r:\n"
    "    try:\n"
    "        importlib.import_module(m)\n"
    "    except Exception as e:\n"
    "        bad.append([m, type(e).__name__, ' '.join(str(e).split())[:80]])\n"
    "print(json.dumps({'py': sys.version.split()[0], 'bad': bad}))\n")


def _doc_tool_exe(key, missing_msg):
    """取工具入口路径；不在就报缺失。返回 (exe, 缺失时的三元组或 None)。"""
    _dt = _cap.require("doc", "doc_tools")
    exe = _dt.tool_paths()[key]
    if not os.path.isfile(exe):
        return exe, ("missing", "", missing_msg)
    return exe, None


def _docenv_bad_text(bad):
    """把探针报的缺项写成人话。「没装」和「装了但导不进来」是两回事，后者要点名异常。"""
    parts = []
    for item in bad:
        if isinstance(item, str):            # 旧探针的格式：只有模块名
            parts.append(item)
            continue
        m, cls, msg = (list(item) + ["", ""])[:3]
        if not cls:
            parts.append(m)
        elif cls == "ModuleNotFoundError" and "No module named" in msg:
            parts.append("%s（没装）" % m)
        else:
            parts.append("%s（%s%s）" % (m, cls, "：" + msg if msg else ""))
    return "、".join(parts)


def probe_docenv():
    """文档运行时：fc-python 把 26 个库导入一遍，再查三个 Node 库的目录。

    起不来或导入超时算 unknown（探测没跑出结论 ≠ 缺失）；
    跑通了但有缺的才算 missing，detail 里写清缺哪一部分、为什么。
    导入超时给 40 秒：正常几秒，首次建 matplotlib 字体缓存也就
    十几秒；MCP 的 doc_tools_status 只等 45 秒，等更久 AI 那边先超时。"""
    _dt = _cap.lookup("doc", "doc_tools")
    if _dt is None:                     # doc 域不在：文档运行时归它管，按缺失报
        return "missing", "", "doc 域未安装，文档工具不可用"
    p = _dt.tool_paths()["fc_python"]
    if not os.path.isfile(p):
        return "missing", "", "缺 fc-python.exe（文档运行时没做好）"
    # 入口目录里混进了裸 Python 入口（旧版制作脚本留下的 python.exe / python3.exe）：
    # doc_tools.path_dirs 会把整个目录挡在 AI 会话的 PATH 外，免得劫持裸 python——
    # 那样 fc-python 也就不在 PATH 上，技能脚本全找不到它。这里若还报「已就绪」，
    # 就没人去重做——保护是对的，但探测得把这种运行时判成过期
    bare = _dt._bare_python_in(os.path.dirname(p))
    if bare:
        # 怎么补按形态说：源码形态有制作通道，到设置页重做即可；
        # 安装包形态没有——那是旧版安装包自带的过期运行时，只能重装
        from .res_install import docenv_buildable
        how = ("到「设置 → 外部依赖安装」重做一次即可" if docenv_buildable()
               else "请用户重新安装前端控制台")
        return ("missing", "",
                "运行时过期：入口目录里有 %s（旧版制作脚本留下的），为免劫持 AI 会话里的"
                "裸 python，它所在的目录没被放进 PATH——%s" % (bare, how))
    code = _DOCENV_PROBE % (_dt.probe_imports(),)
    env = dict(os.environ)
    env["MPLBACKEND"] = "Agg"      # 嵌入式 Python 没有 tkinter
    try:
        # -E：忽略 PYTHON* 环境变量，免得外部的 PYTHONPATH 把缺的库补上
        r = subprocess.run([p, "-E", "-c", code], capture_output=True,
                           text=True, timeout=40, encoding="utf-8",
                           errors="replace", env=env,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        return "unknown", "", "fc-python 起不来或导入超时（%s）" % type(e).__name__
    if r.returncode != 0:
        err = (r.stderr or "").strip().splitlines()
        return "missing", "", "fc-python 异常退出：%s" % (
            err[-1][:80] if err else ("退出码 %s" % r.returncode))
    try:
        j = json.loads((r.stdout or "").strip().splitlines()[-1])
    except Exception:
        return "unknown", "", "fc-python 的探测输出无法解析"
    miss = []
    bad = j.get("bad") or []
    if bad:
        miss.append("缺 Python 库：" + _docenv_bad_text(bad))
    nm = _dt.tool_paths()["node_modules"]
    nb = [n for n in _dt.NODE_LIBS
          if not os.path.isfile(os.path.join(nm, n, "package.json"))]
    if nb:
        miss.append("缺 Node 库：" + "、".join(nb))
    if miss:
        return "missing", str(j.get("py") or ""), "；".join(miss)
    return "ok", str(j.get("py") or ""), ""


def _parse_ver(line, four=False):
    """从 --version 输出里取版本号（最多三段；four=True 时允许四段）。

    Git for Windows 输出 `git version 2.55.0.windows.5`：登记版本是 2.55.0.5（资产名），
    只取三段会探成 2.55.0，界面永远判「可升级」——带 `.windows.N` 的按资产命名规则拼成
    `主.次.修订.N`；直接输出四段的（four=True，git 探测用）照取四段。其它工具取前三段
    或实际段数（node 的 v 前缀会剥掉）。取不到数字时回退成截断原文。"""
    import re
    s = str(line or "").strip()
    m = re.search(r"(\d+\.\d+\.\d+)\.windows\.(\d+)", s, re.I)
    if m:
        return m.group(1) + "." + m.group(2)
    if four:
        m = re.search(r"\d+\.\d+\.\d+\.\d+", s)
        if m:
            return m.group(0)
    m = re.search(r"\d+\.\d+(?:\.\d+)?", s)
    return m.group(0) if m else s[:40]


def _cli_ver(argv, name, use_stderr=False, rc0=True):
    """命令行工具的 --version：把「坏了」和「没跑出结论」分开。

    起不来、超时 → unknown（探测没跑出结论，不是缺失：杀毒首扫、慢盘）。
    跑通了却非零退出、或一个字都不输出 → missing（缺 DLL 时退出码是
    0xC0000135，被安全软件抽走一个文件也是这个样子）。两种都归成
    unknown 的话，坏掉的安装在设置页显示「? 探测超时」，不进红条，
    装完的验证还报成功。
    rc0=False 的工具不看退出码：pdftoppm -v 打印版本后正常就返回 99。
    """
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=8,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        return "unknown", "", "%s 起不来或 --version 超时（%s）" % (name, type(e).__name__)
    out = (r.stdout or "").strip().splitlines()
    if not out and use_stderr:
        out = (r.stderr or "").strip().splitlines()
    if not out:
        return ("missing", "",
                "%s 的 --version 没有输出（退出码 %s）%s，文件可能损坏或被安全软件改过"
                % (name, r.returncode, _exe_broken_hint(r.returncode)))
    if rc0 and r.returncode != 0:
        return ("missing", "",
                "%s 的 --version 退出码 %s，文件可能损坏或被安全软件改过"
                % (name, r.returncode))
    return "ok", _parse_ver(out[0], name == "git"), ""


def _exe_broken_hint(rc):
    """Windows 上进程起不来的几个常见状态码，翻成用户看得懂的话。"""
    return _NTSTATUS_HINTS.get(_ntstatus(rc), "")


# 进程在加载器阶段就失败时的状态码（退出码里是负数）→ 人话
_NTSTATUS_HINTS = {
    0xC0000135: "（缺运行库 DLL）", 0xC0000139: "（运行库版本不对）",
    0xC0000142: "（DLL 初始化失败：多半是系统缺 VC++ 运行库，或运行库坏了）",
    0xC0000005: "（程序自己崩了）", 0xC000007B: "（文件位数不对，32/64 位混了）",
    0xC0000020: "（文件损坏：不是有效的程序映像）",
}


def _ntstatus(rc):
    """进程是不是在加载器阶段就失败的：是就返回那个 32 位状态码（程序自己一行都没
    跑），否则 0——普通退出码 1、81 这类是程序自己返回的，不算。"""
    if not isinstance(rc, int):
        return 0
    n = rc & 0xFFFFFFFF
    return n if n >= 0xC0000000 else 0


# 同一个进程里探测与安装可能同时来补放：串行化，免得两边各拷一份再互相替换
_CRT_LOCK = threading.Lock()


def applocal_crt(kind, root, say=None):
    """把清单登记的 applocal DLL（安装包自带、解包后没放在生效位置的运行库）补进
    程序自己的目录，返回这次补进去的文件名列表。

    为什么要这一步：LibreOffice 的安装包自带 VC++
    运行库（合并模块），正常安装时装进 C:\\Windows\\System32；管理镜像方式解包只把
    文件铺开，运行库落在解出树的 System64\\ 下——Windows 找 DLL 只看程序自己的目录
    和系统目录，不会去那儿。系统里没装过 VC++ 运行库的机器（离线环境里的新机器就是这样）
    soffice 起不来；装过 vc_redist 的机器看不出来，所以容易漏。Poppler、qpdf 的
    运行库本来就在 exe 旁边，Pandoc、Node 只依赖 Windows 10 自带的通用运行库，
    没这个问题（逐个读导入表核过）。

    程序自己的目录排在 DLL 搜索顺序的第一位：放进去之后这一份永远优先于系统里的，
    旧了、坏了都不受影响；不要管理员权限、不动系统（改用 msiexec /i 静默安装能装对，
    但这个包是 ALLUSERS=1，必须提权——用户裁定不走那条路）。同一目录里
    32 位的组件（twain32shim.exe、spsupp_x86.dll）不受影响：加载器撞上位数不符
    的候选会跳过去接着找 SysWOW64。

    幂等：目标已在且大小一致就不动——安装落位、探测前、给会话拼环境前谁都可以调。
    源目录不在（旧包、别的工具）、目标目录不在，什么都不做。拷不动（文件正被占用）
    不抛：这里是顺带的修复，返回已经补上的那几个。"""
    spec = _catalog.applocal(kind)
    if not spec:
        return []
    src_dir, dst_dir = os.path.join(root, spec[0]), os.path.join(root, spec[1])
    if not os.path.isdir(dst_dir):
        # 调用方都是拿入口文件往上两级推出落位目录的。目录不在多半是清单里 entry / dir
        # 改了而这里没跟上——不记一笔的话补放悄悄失效，soffice 起不来却查不到原因
        log.warning("%s 的程序目录 %s 不在，安装包自带的运行库没处放（落位目录按 %s 推出）",
                    kind, dst_dir, root)
        return []               # 程序目录都不在：这棵树是坏的，轮不到这里来补
    try:
        names = sorted(n for n in os.listdir(src_dir) if n.lower().endswith(".dll"))
    except OSError:
        return []
    done = []
    with _CRT_LOCK:
        _sweep_crt_leftovers(dst_dir)
        for n in names:
            src, dst = os.path.join(src_dir, n), os.path.join(dst_dir, n)
            tmp = "%s.fc-new-%d-%d" % (dst, os.getpid(), threading.get_ident())
            try:
                if os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(src):
                    continue
                shutil.copy2(src, tmp)
                _st.replace_retry(tmp, dst)       # 刚写完的文件可能正被安全软件扫：带重试
            except OSError as e:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                log.warning("把 %s 自带的 %s 放进程序目录没做成：%s", kind, n, e)
                continue
            done.append(n)
    if done:
        log.info("已把 %s 自带的运行库放进程序目录：%s", kind, "、".join(done))
        if say:
            say("· 把安装包自带的运行库放进程序目录（%d 个）" % len(done))
    return done


# 半截文件放置多久才算没人要：拷一个运行库是毫秒级的事，正被写着的不会放到这个数
_CRT_LEFTOVER_AGE = 600.0


def _sweep_crt_leftovers(dst_dir):
    """清掉上次补放到一半被打断（进程被杀、断电）留在程序目录里的半截文件。

    拷贝是「先写成 <目标>.fc-new-<进程>-<线程>，再换名成目标」；换名之前进程没了，
    半截文件就留在正式目录里。名字不以 .dll 结尾，加载器不会拿它当运行库，只是占
    地方——探测与给会话拼环境那两条路直接写在正式目录上，没有别的清理会走到这里。
    只清放了一会儿的：刚建出来的可能是另一个进程正在写（本进程的由 _CRT_LOCK 串行）。"""
    cutoff = time.time() - _CRT_LEFTOVER_AGE
    try:
        names = os.listdir(dst_dir)
    except OSError:
        return
    for n in names:
        if ".fc-new-" not in n:
            continue
        p = os.path.join(dst_dir, n)
        try:
            if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
                os.remove(p)
        except OSError:
            pass            # 被占用 / 刚被别人清掉：下次再说


def _applocal(kind, root):
    """探测与拼环境前的顺带修复：补放本身坏了也不许影响正事，只记日志。"""
    try:
        return applocal_crt(kind, root)
    except Exception as e:
        log.warning("补放 %s 自带的运行库没做成：%s", kind, e)
        return []


def probe_qpdf():
    exe, miss = _doc_tool_exe("qpdf", "缺 qpdf.exe（文档运行时没做好）")
    if miss:
        return miss
    return _cli_ver([exe, "--version"], "qpdf")


def probe_pandoc():
    exe, miss = _doc_tool_exe("pandoc", "pandoc.exe 不在")
    if miss:
        return miss
    return _cli_ver([exe, "--version"], "pandoc")


def probe_poppler():
    exe, miss = _doc_tool_exe("poppler", "pdftoppm.exe 不在")
    if miss:
        return miss
    # pdftoppm -v 的输出在标准错误里；它打印完版本正常就返回 99，不能按退出码判坏
    return _cli_ver([exe, "-v"], "pdftoppm", use_stderr=True, rc0=False)


def probe_libreoffice():
    """LibreOffice：冷启动可能十几秒，超时给 30 秒。

    Windows 上 soffice.exe 是 GUI 子系统，--version 的输出经管道不一定拿得到
    （soffice.com 才是控制台入口）——有 .com 就优先用它。版本拿不到但进程正常
    退出也算就绪：装完要靠这条确认，不能因为没输出把好安装判成失败。
    探测带私有的配置目录（-env:UserInstallation）：不带的话，--version 会在
    用户的 %APPDATA%\\LibreOffice 下建 profile，一次「看看装没装」的探测不该动
    用户自己的 LibreOffice 配置。【待验证】个别版本对 --version 与 -env 同给
    的反应没实测过；探不出结论只会落成 unknown（稍后复查），不会误判缺失。
    【待验证】镜像方式解出来的包这样探的结果，要等用户制作后确认。

    起进程之前先把安装包自带、却没放在生效位置的运行库补上（applocal_crt）：已经
    装好的机器升级到这里，靠的就是这一次探测自修复。
    进程在加载器阶段就失败（退出码是 NTSTATUS：缺运行库 0xC0000135、运行库版本不对
    0xC0000139、DLL 初始化失败 0xC0000142…）算 missing，不算 unknown——那是「装了但
    起不来」：要进红条、装完的验证要报失败，自动准备才不会再当成「已安装，跳过」
    （否则装完了、界面不报失败、soffice 一直起不来）。
    普通的非零退出码（1、81 这类是 soffice 自己返回的）仍然算 unknown。"""
    exe, miss = _doc_tool_exe("libreoffice", "soffice.exe 不在")
    if miss:
        return miss
    com = os.path.splitext(exe)[0] + ".com"
    if os.path.isfile(com):
        exe = com
    healed = _applocal("libreoffice", os.path.dirname(os.path.dirname(exe)))
    prof = tempfile.mkdtemp(prefix="fc_lo_probe_")
    try:
        r = subprocess.run([exe, "-env:UserInstallation=" + _dir_uri(prof), "--version"],
                           capture_output=True, text=True, timeout=30,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        return "unknown", "", "soffice 起不来或 --version 超时（%s）" % type(e).__name__
    finally:
        shutil.rmtree(prof, ignore_errors=True)
    out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip().splitlines()
    ver = _parse_ver(out[0]) if out else ""
    if r.returncode == 0:
        return ("ok", ver, "" if ver else "已安装（版本号没取到）")
    if _ntstatus(r.returncode):
        detail = "soffice 起不来（退出码 %s）%s" % (r.returncode, _exe_broken_hint(r.returncode))
        if healed:
            detail += "；已自动补放安装包自带的运行库，还是不行——请双击 soffice.exe 看系统怎么报"
        return "missing", "", detail
    return "unknown", "", "soffice --version 退出码 %s" % r.returncode


def _dir_uri(path):
    """本地目录 → file:/// URI（LibreOffice 的 -env:UserInstallation 要这个格式）。"""
    url = os.path.abspath(path).replace("\\", "/")
    from urllib.parse import quote
    return "file:///" + quote(url, safe="/:")       # 盘符里的冒号不能编码


def install_channels(kind):
    """这一项能从哪条通道装：(离线资源包, 在线)。

    两条都不是的只能随安装包自带，缺失时设置页不该把它们勾进安装请求。
    文档运行时与 qpdf 按形态分（用户令「调试机是一切资源的源头」）：
    源码形态有「制作」通道——安装包里的它们就是从这台机器出的；安装包形态没有。"""
    from . import res_install as _ri
    offline = kind in _ri.ORDER
    online = ((kind in _ri.ONLINE_URLS or kind in ("claude", "codegraph", "pydeps")
               or (kind in _ri.DOCENV_KINDS and _ri.docenv_buildable()))
              and kind not in _ri.ONLINE_UNSUPPORTED)
    return offline, online


_PROBES.update({"docenv": probe_docenv, "qpdf": probe_qpdf,
                "pandoc": probe_pandoc, "poppler": probe_poppler,
                "libreoffice": probe_libreoffice})


def probe_all(use_cache=True, kinds=None, refresh=False):
    """统一检测入口。返回
        {"ok": bool, "items": [...], "hard_missing": [...], "soft_missing": [...]}
    每项：{kind, name, hard, ok, state, ver, detail, fix, group, effect, offline, online}

    use_cache=False：这一轮不读缓存也不写。refresh=True：不读缓存，但把结果
    写进去（设置页「重新检测」用的是它——走缓存的话点了一样不变）。

    kinds：只探指定子集（None=全部）。全部为软项探测（含 HTTP/子进程，
    onlyoffice 实测 4s）——只在设置页/状态轮询里用，不进启动关键路径。
    带.effect 的条目缺失时，effect 并进 detail：两个前端列表显示的都是
    detail || fix，这样「缺了影响什么」不用改渲染就会出现。

    过期的探测并行跑：串行时最坏耗时是各项超时之和
    （docenv 40 秒 + LibreOffice 30 秒 + …），设置页要等那么久才出结果。
    unknown 的结论不进长缓存：探测没跑出结论（LibreOffice 刚装完首扫超时
    一次）若按清单的长缓存，期间点「重新检测」也不变；unknown 的
    TTL 压到 15 秒。
    """
    state_file = _state_file()
    cache = _read_state() if use_cache else {}
    cached = ({} if refresh else (cache.get("last_probe") or {})) if use_cache else {}
    items, hard_miss, soft_miss = [], [], []
    # 第一遍：挑出缓存过期、要真探的
    todo, fresh = [], {}
    for m in MANIFEST:
        k = m["kind"]
        if kinds is not None and k not in kinds:
            continue
        if k == "electron" and not _electron_needed():
            continue        # 发布版 Setup 自带壳：这项不探、不进列表、不进红条
        c = cached.get(k)
        if c and time_ok(c.get("ts"), c.get("ttl", m.get("ttl"))):
            fresh[k] = (c["state"], c.get("ver", ""), c.get("detail", ""))
        else:
            todo.append(k)
    # 第二遍：并行探，结果按清单顺序收集
    def _one(k):
        try:
            return _PROBES[k]()
        except Exception as e:
            return "unknown", "", str(e)[:80]
    if todo:
        from concurrent.futures import ThreadPoolExecutor
        # 最多 4 个一起：再多的话慢机上子进程互相抢，反而把好安装探成超时
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="fcprobe") as ex:
            for k, res in zip(todo, ex.map(_one, todo)):
                fresh[k] = res
    for m in MANIFEST:
        k = m["kind"]
        if k not in fresh:
            continue
        st, ver, detail = fresh[k]
        if use_cache:
            ttl = m.get("ttl")
            if st == "unknown":
                ttl = min(ttl or _PROBE_TTL, 15)
            cached[k] = {"state": st, "ver": ver, "detail": detail,
                         "ts": _now(), "ttl": ttl}
        ok = st == "ok"
        effect = m.get("effect") or ""
        if effect and not ok and st != "unknown":
            # 探测函数只写「具体缺什么」，「缺了影响什么」在这里统一并进去
            detail = (detail + "；" if detail else "") + effect
        # 能从哪条通道装：前端据此决定一项能不能勾——两条通道
        # 都没有的勾了也装不了，勾上只会让安装按钮一点就报「未知资源」。
        # docenv、qpdf 只在源码形态有通道（安装包形态随包自带）
        item_offline, item_online = install_channels(k)
        fix = m["fix"]
        if item_online and k in ("docenv", "qpdf"):
            # 「随安装包自带」是给安装包用户看的；源码形态下 AI 工具 doc_tools_status
            # 按它拼「怎么补」，得说成这里能做
            fix = "在线制作"
        item = {"kind": k, "name": m["name"], "hard": m["hard"],
                "ok": ok, "state": st, "ver": ver, "detail": detail,
                "fix": fix, "offline": item_offline, "online": item_online}
        if m.get("group"):
            item["group"] = m["group"]
        if effect:
            item["effect"] = effect
        items.append(item)
        # unknown=探测没跑出结论，不是缺失——塞进 hard/soft_missing 会
        # 让顶层 ok 变 false，慢机上「装了但 --version 超时」整包自检就报不通过。
        if not ok and st != "unknown":
            (hard_miss if m["hard"] else soft_miss).append(k)
    if use_cache:
        _write_state({"last_probe": cached})
    return {"ok": not hard_miss, "items": items,
            "hard_missing": hard_miss, "soft_missing": soft_miss}


_PROBE_TTL = 60     # 探测结果缓存 60s——前端轮询不重复起子进程


def time_ok(ts, ttl=None):
    """缓存还在不在有效期内。ttl 不给用 _PROBE_TTL（60s）。"""
    import datetime
    try:
        t = datetime.datetime.fromisoformat(ts)
        return (datetime.datetime.now() - t).total_seconds() < (ttl or _PROBE_TTL)
    except Exception:
        return False


def _now():
    import datetime
    return datetime.datetime.now().isoformat(timespec="seconds")


_HARD = ()   # 启动硬闸门已退役（Electron 自带 Chromium，全部资源均可选）
_state_lock = __import__("threading").Lock()


def _state_file():
    return os.path.join(app_dir(), "offline_runtime", ".fcpk.json")


def _read_state():
    try:
        with open(_state_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _pop_state(key):
    """锁内单键删除（read-pop-write 快照回写会覆盖并发写）。"""
    with _state_lock:
        cur = _read_state()
        cur.pop(key, None)
        p = _state_file()
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cur, f, ensure_ascii=False, indent=2)
            _st.replace_retry(tmp, p, budget=_st.REPLACE_WAIT)   # 刚写完的 tmp 可能正被扫：带上界等
        except OSError:
            pass


def _write_state(d):
    """合并写（只覆盖给定键，别把已装清单抹掉）。锁内读改写——不持锁的话
    并发 /status 轮询与安装收尾会互相覆盖。"""
    with _state_lock:
        cur = _read_state()
        cur.update(d or {})
        p = _state_file()
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cur, f, ensure_ascii=False, indent=2)
            _st.replace_retry(tmp, p, budget=_st.REPLACE_WAIT)   # 同 _pop_state
        except OSError:
            pass


def soft_report():
    """软资源缺失时的状态缓存（前端启动后 GET /api/resources/status 读）。
    不做任何 UI——前端负责呈现常驻红条。"""
    try:
        return probe_all(use_cache=True)
    except Exception:
        return {"ok": True, "items": [], "hard_missing": [], "soft_missing": []}
