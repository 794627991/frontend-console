# -*- coding: utf-8 -*-
"""文档运行时与内置技能（设计文档 6.8、6.10、6.11）。

用户决策的落点（编号见设计文档第 1 章）：
  D07  qpdf 随安装包带；Pandoc、Poppler、LibreOffice 走离线资源包
  D08  Python 运行时、依赖库、Node 库随安装包装全，不在用户机器上联网装
  D09  没装齐时用户能知道哪些功能用不了
  D11  启动 AI 时注入 PATH，并给 AI 用法说明
  D12  把 ZCode 里必要的文档 skill 搬进工具

本模块只做三件事，全是纯逻辑、不碰界面：
  1. 运行时目录定位（docenv_dir / runtime_root / tool_paths）
  2. 环境注入（build_env）——只注入到 AI 会话的子进程，不改系统 PATH
  3. 内置技能同步（sync_skills）——同步到 ~/.claude/skills，AI 才能发现

**不联网安装**（A12）：缺工具时由 AI 在回复里说明并指向「设置 → 外部依赖
安装」。制作 docenv 的脚本（tools/build_docenv.py）能不能由 AI 执行，见 AGENTS.md
权限铁律。

进程拓扑（2026-11-30 自审 R-0）：本模块跑在 worker 进程（AI 会话所在的那个），
而校验令牌的 /api/doc/page/* 与读同步状态的 /api/resources/status 在主进程。
令牌与同步状态的真源在主进程，这里经 register_token / revoke_token /
push_sync_status 送过去（见 src/doc_api.py 文件头的说明）。
"""
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request

from src import app_state as _st
from . import doc_store as _ds
from .doc_anchor import EXT_KIND, KIND_IMAGE, KIND_TEXT

log = logging.getLogger(__name__)


# res_boot 与 skills_repo 故意走直接 import、**不走能力表**（2026-12-03 审计 P1）。
# 本模块属于 doc 域（主进程侧插件），但 harness/session.py 的 _doc_env()（worker
# 每条会话必经）会导入并调用本模块的 sync_skills / build_env。能力表按进程隔离
# ——worker 里查不到主进程侧插件提供的 res/res_boot 与 harness/skills_repo，查表
# 必然落空（用户机器上实锤：每条新会话「文档运行时的环境注入失败」、内置技能
# 一个都不落位）。跨进程的按需依赖一律直接 import 并接住 ImportError。
def _res_boot():
    """离线资源落点的口径在 res_boot 里；res 域不在时返回 None。"""
    try:
        from src.res import res_boot
    except ImportError:
        return None
    return res_boot


def _skills_repo():
    """技能落位的白名单校验与原子替换在 skills_repo 里；harness 域不在时返回 None。"""
    try:
        from src.harness import skills_repo
    except ImportError:
        return None
    return skills_repo

# 拉起 worker 时主进程注入的内部密钥（worker_app._spawn_cmd）。它只能留在
# worker 自己手里：构造 AI 子进程的环境时必须把它剔掉（SECRET_ENV），
# 否则 AI 的脚本就能拿它给自己发令牌
SECRET_ENV = "FC_INTERNAL_SECRET"

# ---------------------------------------------------------------------
# 清单
# ---------------------------------------------------------------------

# 26 个依赖库：(发行包名, 导入名)。探测时逐个导入；版本锁定见
# skills/_shared/requirements-doc.lock.txt（设计附录 A.2）。
# PyMuPDF 锁 1.28.2（A02：2.x 的 Windows 包 60.1MB，skill 只用老接口）。
PY_LIBS = (
    ("PyMuPDF", "pymupdf"),
    ("numpy", "numpy"),
    ("pandas", "pandas"),
    ("matplotlib", "matplotlib"),
    ("pdfminer.six", "pdfminer"),
    ("pillow", "PIL"),
    ("pypdfium2", "pypdfium2"),
    ("lxml", "lxml"),
    ("pikepdf", "pikepdf"),
    ("reportlab", "reportlab"),
    ("python-pptx", "pptx"),
    ("pytz", "pytz"),
    ("pypdf", "pypdf"),
    ("tzdata", "tzdata"),
    ("python-docx", "docx"),
    ("openpyxl", "openpyxl"),
    ("XlsxWriter", "xlsxwriter"),
    ("pdfplumber", "pdfplumber"),
    ("python-dateutil", "dateutil"),
    ("packaging", "packaging"),
    ("defusedxml", "defusedxml"),
    ("pdf2image", "pdf2image"),
    ("et-xmlfile", "et_xmlfile"),
    ("typing_extensions", "typing_extensions"),
    ("deprecation", "deprecation"),
    ("six", "six"),
)
NODE_LIBS = ("docx", "pptxgenjs", "pdf-lib")

# 技能脚本实际 import 的旧别名：pdf.py、pdf_qa.py、poster_validate.py 全部写的是
# `import fitz`。PyMuPDF 从 1.24.3 起主模块改名为 pymupdf，fitz 作为兼容别名保留；
# 新名字在、旧别名不在的话，只验 pymupdf 会把运行时误报成就绪而技能脚本全挂。
# 所以探测时两个名字都要导入一遍。
PY_IMPORT_ALIASES = ("fitz",)


def probe_imports():
    """docenv 探针逐个导入的模块名：26 个库的导入名，加上技能脚本用到的别名。"""
    return [imp for _n, imp in PY_LIBS] + list(PY_IMPORT_ALIASES)

# 内置技能：四个生产 skill 加四个面板说明（A03），加一份 AI 浏览器用法说明
# （2026-12-03 用户令：用法跟着工具走，工具内每条会话都知道）。前八个是文档
# 技能、靠文档运行时；ai-browser 不依赖运行时，只是使用说明。
BUILTIN_SKILLS = ("docx", "pdf", "xlsx", "pptx",
                  "docx-viewer", "pdf-viewer", "xlsx-viewer", "pptx-viewer",
                  "ai-browser")

# 内置技能装进用户技能目录时的**落点名前缀**（2026-12-01 用户令）。
#
# 起因：用户的 ~/.claude/skills/ 里常有同名技能——自己的、或别的工具建的
# junction（指向别处另一套 docx/pdf/xlsx/pptx）。工程师说「内置的技能要优先」，
# 又不想覆盖/改动用户原有的东西（junction 目标还在，工具设计也不穿透写）。
#
# 做法：内置技能装成带前缀的独立名字（fc-docx、fc-pdf…），与用户的并存，
# AI 会话里两个技能都能发现。SKILL.md 的 description 里点名「优先用本工具
# 内置版本」，由模型据此选择；名字本身也带 fc- 标识，用户一眼能认出哪个是
# 本工具装的。**不改用户原有的任何文件**（不覆盖、不改名、不删）。
#
# 只对「有同名冲突风险」的加前缀：四个生产技能，加上 AI 浏览器用法说明
# （「ai-browser」这类通用名字，用户自己装一个的可能性不小）。面板说明
# （docx-viewer 等）名字本来就不冲突，保持原名，免得文档里所有「用
# docx-viewer」的引用都要改。
BUILTIN_PREFIX = "fc-"
PREFIXED_SKILLS = ("docx", "pdf", "xlsx", "pptx", "ai-browser")


def install_name(name):
    """内置技能在用户技能目录里的落点名（带前缀的那些，其余保持原名）。"""
    return (BUILTIN_PREFIX + name) if name in PREFIXED_SKILLS else name


DOC_GROUP = "doc"     # res_boot.MANIFEST 里文档工具的分组标记


# ---------------------------------------------------------------------
# 目录定位
# ---------------------------------------------------------------------

def skills_src_dir():
    """内置技能的源目录（入库的 skills/；打包后在 _internal\\skills）。

    2026-12-02 阶段 1：基址收敛到 app_state.SKILLS_DIR（与 server 的
    VENDOR_DIR 同口径）。共享脚本（_shared/）只放在这里，不同步进用户的
    技能目录。"""
    return _st.SKILLS_DIR


def docenv_dir():
    """文档运行时目录。打包后在 _internal\\docenv，升级时随 backend 整体替换。

    不能放到 data\\ 下面（用户数据升级时保留，运行时要被替换）。
    2026-12-02 阶段 1：收敛到 app_state.DOCENV_DIR。"""
    return _st.DOCENV_DIR


def runtime_root():
    """离线资源的落点（与 res_install.runtime_root 同口径）。

    这里惰性取 res_boot.app_dir()：frozen 下它是 exe 所在目录，和
    BASE_DIR（_internal）不是同一个地方。res_boot 的探测函数反过来也会
    惰性 import 本模块，两边都不在模块顶层互相引用。"""
    rb = _res_boot()        # 直接 import，不走能力表——见 _res_boot 上方
    if rb is None:
        raise RuntimeError("离线资源的落点算不出来：res 域（res_boot）不可用")
    return os.path.join(rb.app_dir(), "offline_runtime")


def tool_paths():
    """各工具入口的绝对路径。只算路径、不判存在——探测与注入共用这一份。"""
    env = docenv_dir()
    rt = runtime_root()
    return {
        "fc_python": os.path.join(env, "python", "fc-python.exe"),
        "qpdf": os.path.join(env, "qpdf", "qpdf.exe"),
        "node_modules": os.path.join(env, "node_modules"),
        "pandoc": os.path.join(rt, "pandoc", "pandoc.exe"),
        "poppler": os.path.join(rt, "poppler", "library", "bin", "pdftoppm.exe"),
        "libreoffice": os.path.join(rt, "libreoffice", "program", "soffice.exe"),
    }


def node_libs_ready():
    """三个 Node 库的 package.json 都在。"""
    nm = tool_paths()["node_modules"]
    return all(os.path.isfile(os.path.join(nm, n, "package.json")) for n in NODE_LIBS)


def docenv_ready():
    """docenv 做好了没有。以专用入口、Python 库目录、三个 Node 库都在为准——
    目录建了一半不能对外宣称可用，否则技能一跑就报缺模块（2026-11-30 自审
    R-8：原来只看一个 exe 和一个空目录）。

    入口目录里混进了裸 Python 入口（旧版制作脚本留下的）也算没做好：path_dirs 会把
    整个目录挡在 AI 会话的 PATH 外，技能脚本找不到 fc-python。与运行时探针
    （res_boot.probe_docenv）同一判据（2026-12-01 对抗审：探针判了过期，这里没跟上，
    技能仍被告知运行时在）。"""
    p = tool_paths()
    return (os.path.isfile(p["fc_python"])
            and not _bare_python_in(os.path.dirname(p["fc_python"]))
            and os.path.isdir(os.path.join(docenv_dir(), "python", "Lib", "site-packages"))
            and node_libs_ready())


def node_runtime():
    """PATH 上的 node 可执行文件；没有返回空串。

    Node 运行时不随 docenv（用户裁定 2026-11-30）：三个渲染脚本和 docx-js /
    pptxgenjs 都靠系统 PATH 上的 node。缺了要如实报，并指向工具已有的
    Node 安装入口（设置 → 外部依赖安装）。"""
    try:
        return shutil.which("node") or ""
    except Exception:
        return ""


def backend_url():
    """后端自己的地址，给网页转 PDF 的脚本用（设计 6.7.6）。

    取锚点 endpoint.json 的 url（每次启动都变，不能记忆）。读不到返回空串，
    调用方据此不设 FC_BACKEND_URL。"""
    try:
        path = os.environ.get("FC_ENDPOINT_FILE") or os.path.join(_st.HOME_DIR, "endpoint.json")
        with open(path, encoding="utf-8") as f:
            return str((json.load(f) or {}).get("url") or "").rstrip("/")
    except Exception:
        return ""


# ---------------------------------------------------------------------
# worker → 主进程（2026-11-30 自审 R-0 / R-2）
# ---------------------------------------------------------------------

def in_worker():
    """本进程是不是被主进程拉起的 worker（拉起时注入了内部密钥）。
    CLAUDE_INLINE=1 的单进程形态下没有密钥，令牌表与本进程就是同一个。"""
    return bool(os.environ.get(SECRET_ENV))


def _bridge(op, timeout=10.0, **payload):
    """调主进程的内部通道。失败抛异常，由调用方决定要不要紧。"""
    base = backend_url()
    if not base:
        raise RuntimeError("读不到后端地址（endpoint.json）")
    data = json.dumps(dict(payload, op=op), ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base + "/api/doc/page/bridge", data=data, method="POST",
        headers={"Content-Type": "application/json",
                 "X-FC-Internal": os.environ.get(SECRET_ENV, "")})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        j = json.loads(resp.read().decode("utf-8"))
    if not isinstance(j, dict) or not j.get("ok"):
        raise RuntimeError((j or {}).get("err") if isinstance(j, dict) else "主进程没有回应")
    return j


def register_token(sid):
    """给一个 AI 会话登记网页转 PDF 的令牌，返回令牌。

    登记不上（主进程没起来、超时）返回空串——调用方据此不设 FC_DOC_TOKEN，
    网页转 PDF 不可用，其余的环境照常注入。"""
    try:
        if in_worker():
            return str(_bridge("register", sid=sid).get("token") or "")
        return _ds.register_doc_token(sid)
    except Exception as e:
        log.warning("网页转 PDF 的令牌登记失败（%s 会话用不了）：%s", sid[:12], e)
        return ""


def revoke_token(sid, urgent=False):
    """AI 会话结束：撤销它的令牌，并关掉它名下的页面会话、放掉会话锁。

    urgent=True 用更短的等待：调用方正持有会话的启动锁，不能被网络拖住。"""
    try:
        if in_worker():
            _bridge("revoke", timeout=3.0 if urgent else 10.0, sid=sid)
        else:
            _ds.revoke_doc_token(sid)
            from . import doc_api
            doc_api.release_pages_of(sid)
    except Exception as e:
        log.warning("网页转 PDF 的令牌撤销失败（页面会话会由空闲回收收掉）：%s", e)


def push_sync_status(status):
    """把内置技能的同步结果送到主进程——设置页从那里读。送不到就算了，
    下一次 AI 会话启动时会再送。"""
    try:
        if in_worker():
            _bridge("sync_status", status=status)
        else:
            _ds.set_doc_skills_status(status)
    except Exception as e:
        log.warning("技能同步状态没能送到主进程：%s", e)


# ---------------------------------------------------------------------
# 文档面板的自动打开（2026-12-04 用户令：「边做边看」）
# ---------------------------------------------------------------------
# 用户原话：「只要是在工具内生成任何相关文档，必须侧边栏打开，给用户看！……不可能让
# 用户每次手动开吧？」提示词管不住这件事——系统提示与内置技能都写了，AI 做一份 18 页
# PPT 仍然全部做完才回复。所以「必须」落在工具身上：harness 的文档监视
# （src/harness/doc_watch.py）看见 AI 刚生成 / 改了一份文档就调 open_in_panel。
# 常驻、没有开关。

# EXT_KIND 里面板**渲染不了**的那几种。doc / xls / csv / ppt 进 EXT_KIND 是给锚点
# 归类、read_document、聊天流里的链接用的；面板的渲染引擎只认各自的原生格式
# （web/js/doc/office-engine.js 的 openDocument 把字节流直接喂给 pptx 渲染器 /
# react-xlsx，没有格式嗅探；.doc 走 docx-preview），查看技能也写着「.ppt 不能直接
# 打开」「.csv 不能在分屏里打开」。自动打开不认它们——打开一个渲染不了的，面板停在
# 一片错误上，还把后面真能看的交付物挡在外面：数据分析先落一个中间 CSV 再出图，
# 面板就永远停在那个 CSV 上。面板哪天真支持了一种，从这里拿掉即可。
PANEL_UNRENDERED = frozenset(("doc", "xls", "csv", "ppt"))

# 自动打开认的扩展名；其中图片的那部分单独给出（监视用「办公文档优先于图片」）。
# 底表是 doc_anchor.EXT_KIND，减去两类：
#   · 面板渲染不了的（PANEL_UNRENDERED）；
#   · 纯文本类 txt / json（KIND_TEXT）——面板能显示，但一律不自动打开。它们是过程副产物
#     最多的两种类型：装一次依赖就落一个 package-lock.json，在工具自己的仓库里开会话时
#     工具每回合都在写 data\ 下的状态 json；AI 回复里顺带提一句配置文件也算「点名」。
#     2026-12-04 加文本类进面板时定的是「只认 AI 点名的」（目录扫描不认），实际用下来
#     误报还是太多（用户令 2026-12-06：「json 和 txt 不要打开了，太容易误报，没用的 json
#     也被打开了。md 还是要的，这个有用」）。md（KIND_MD）不在这一类里，照常自动打开。
# 这一组**只管自动打开**（文档监视拿它抽路径、扫目录）；面板显示不显示一种类型另说——
# 面板能显示而这里不认的，AI 要给人看就自己调 open_document。
# 从底表按 kind 派生，不手写扩展名：往后把别的扩展名归进纯文本这一类，它自动就不自动
# 打开；要一种文本自动打开，另起一个 kind（md 就是这么单列的）。
AUTO_OPEN_EXTS = tuple(sorted(e for e, k in EXT_KIND.items()
                              if e not in PANEL_UNRENDERED and k != KIND_TEXT))
AUTO_OPEN_IMAGE_EXTS = tuple(sorted(e for e, k in EXT_KIND.items() if k == KIND_IMAGE))


def open_in_panel(path, sid, timeout=None):
    """在 AI 会话页右侧的文档面板打开一份文档。

    走的是与 open_document 同一条通道：面板展开、AI 文档标签换成这一份、索引登记。
    worker 里经内部通道请主进程做（面板与索引都在主进程）；单进程形态下本进程就是
    主进程。``sid`` 是发起它的会话：随打开请求一路带到前端（doc_open 帧的 ``sid``），
    不是当前显示的会话时前端只把这份文档记到那个会话名下、不动当前面板——后台会话、
    机器人会话落的文件不顶掉用户正看着的这一页。两条分流都要带上它：单进程形态下
    所有会话都在本进程里，漏了它就没有任何分流（2026-12-04 对抗审计）。

    返回 (打开没有, 说明)。说明非空的一种：主进程判定面板里已经是这一份且没变、没有
    推打开请求（``shown``）——调用方据实记日志，别记成「打开了」。打不开只返回 False
    ——自动打开不许打断会话。**别在会话的事件线程里调**：前端解析大文件时这里会等到
    回传（默认 WAIT_OPEN）。

    ``path`` 要给绝对路径（监视给的就是）：单进程形态下本函数跑在监视线程里、不在
    请求上下文内，没有「这次请求的基准目录」可用。也是因为这个，失败说明不取自
    _open_or_refetch 返回的错误响应——那是 jsonify 构造的，在应用上下文之外会抛，
    真实原因（文件不存在 / 面板没响应）就被一句「Working outside of application
    context」遮掉了。"""
    wait = _ds.WAIT_OPEN if timeout is None else timeout
    try:
        if in_worker():
            try:
                r = _bridge("open", timeout=wait + 10.0, sid=sid, path=path)
            except urllib.error.HTTPError as e:
                return False, _http_detail(e)
            if isinstance(r, dict) and r.get("shown"):
                return True, "面板里已经是这一份且没变，没有动"
            return True, ""
        try:
            _ds.validate_path(path)
        except _ds.DocError as e:
            return False, e.msg                   # 路径校验不依赖应用上下文：先给出干净的说明
        from . import doc_api                     # 域内相对导入：doc_api 不对外导出
        try:
            _p, _kind, _entry, err = doc_api._open_or_refetch(path, "", sid=sid)
        except RuntimeError as e:
            if "application context" in str(e):
                return False, "文档面板没有响应"  # 等前端回传失败 / 超时：_open 构造错误响应时才抛
            raise
        if err:
            why = err[0].get_json().get("err") if hasattr(err[0], "get_json") else "打开失败"
            return False, str(why or "打开失败")
        return True, ""
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)


def _http_detail(e):
    """内部通道 4xx 的正文是 {"ok": false, "err": "…"}——把主进程给的文案带出来，
    别只剩一句「HTTP Error 400」。"""
    try:
        j = json.loads(e.read().decode("utf-8"))
        return str((j or {}).get("err") or e)
    except Exception:
        return str(e)


# ---------------------------------------------------------------------
# 环境注入
# ---------------------------------------------------------------------

# 不许经 PATH 进入 AI 会话的裸 Python 入口。用户裁定「入口只留 fc-python.exe」
# 就是为了不劫持 AI 会话里的裸 `python`（a712）。
_BARE_PYTHON = ("python.exe", "python3.exe", "pythonw.exe")


def _bare_python_in(d):
    """目录里有没有裸 Python 入口（文件，或同名的目录）；有就返回名字。
    判据与发布守卫（build.py 用 exists）、制作脚本的自检一致——2026-12-01 对抗审：
    原来按 listdir 的文件名匹配，目录叫 python.exe 时这里判「有」、那边判「无」，
    设置页永远说过期而打包那边永远放行。"""
    for n in _BARE_PYTHON:
        if os.path.lexists(os.path.join(d, n)):
            return n
    return ""


def path_dirs():
    """要前置到 AI 子进程 PATH 的工具目录（设计 6.8.3）。

    **LibreOffice 的 program 目录故意不进**（2026-11-30 工具内 AI 实测）：
    那个目录里有 28 个 exe，除了 soffice 还自带一个 `python.exe`（LibreOffice
    自己的 Python 3.13）。把它整个前置到 PATH，AI 会话里裸 `python` 就被劫持
    过去——a712「入口只留 fc-python.exe」的裁定被这一步绕开了。技能调受管的
    LibreOffice 全走 `FC_LIBREOFFICE` 给的绝对路径（`skills/_shared/
    fc_libreoffice.py`），PATH 上有它没有收益；系统版本的兜底查找反而更干净
    （不再把资源包里那份误认成系统装的）。

    其余目录里混进裸 Python 入口时**整个目录跳过**并告警，不让它进会话。"""
    p = tool_paths()
    out = []
    for d in (os.path.dirname(p["fc_python"]), os.path.dirname(p["qpdf"]),
              os.path.dirname(p["pandoc"]), os.path.dirname(p["poppler"])):
        if not os.path.isdir(d):
            continue
        bare = _bare_python_in(d)
        if bare:
            log.warning("目录 %s 里有 %s，不把它放进 AI 会话的 PATH（会劫持裸 python）", d, bare)
            continue
        out.append(d)
    return out


def build_env(token=None, backend=None, base_env=None):
    """返回要合并进 AI 会话子进程环境的字典（设计 6.8.3）。

    base_env 只用来取原有的 PATH / NODE_PATH，默认取本进程的。
    目录不存在时对应的条目不加进 PATH；docenv 没做好时不设 FC_DOC_ENV，
    也不设那几个只对文档脚本有意义的变量（MPLBACKEND 等）——它们会改变
    AI 跑的任何 Python 脚本的默认行为，没有文档运行时就不该往外泼。
    """
    base = os.environ if base_env is None else base_env
    p = tool_paths()
    pre = path_dirs()
    out = {}
    if pre:
        # 原来的 PATH 为空时不要在尾巴上多留一个分隔符（自审 R-P3）
        old_path = (base.get("PATH") or "").strip()
        out["PATH"] = os.pathsep.join(pre + ([old_path] if old_path else []))
    # 工具目录里的运行时（随安装包自带的 Node、首启自动装进来的 Git / Claude CLI）：
    # AI 会话里 node / git / bash 都要能用。每次起会话现算——worker 进程启动的那一刻
    # 那份可能还没装好，不能只在进程启动时算一次。Git 的那批与 Windows 同名的小工具
    # （find / sort）排在 PATH 末尾，不遮蔽系统的。
    # 这份 out 会整个盖到子进程环境上，所以 PATH 一旦写进去就必须是完整的（带上原有的
    # 那一段）——没有文档工具目录时上面不会设 PATH，这里要把原有的那段先接上再前置
    _rb = _res_boot()
    if _rb is not None:
        if "PATH" not in out and (base.get("PATH") or "").strip():
            out["PATH"] = base["PATH"]
        if not _rb.prepend_runtime_paths(out) and not pre:
            out.pop("PATH", None)            # 一个目录都没加：别凭空造一个只有旧值的键
    if os.path.isdir(p["node_modules"]):
        old = (base.get("NODE_PATH") or "").strip()
        out["NODE_PATH"] = (p["node_modules"] + (os.pathsep + old if old else ""))
    if docenv_ready():
        # FC_DOC_ENV 替代 ZCode 的 ZCODE_PREINSTALLED_TOOLS_AVAILABLE：技能据此
        # 判断运行时在不在
        out["FC_DOC_ENV"] = "1"
        # 嵌入式 Python 没有 tkinter：matplotlib 找不到它会崩，用 Agg 后端
        out["MPLBACKEND"] = "Agg"
        out["PYTHONUTF8"] = "1"
        out["PYTHONIOENCODING"] = "utf-8"
        # 别往技能目录里写字节码缓存：同步判断「用户改没改过」时不用再提防它
        # （嵌入式解释器带 -E，这个变量对它未必生效；对 AI 另起的 Python 都生效）
        out["PYTHONDONTWRITEBYTECODE"] = "1"
    if os.path.isdir(skills_src_dir()):
        out["FC_SKILLS_DIR"] = skills_src_dir()
    if os.path.isfile(p["libreoffice"]):
        # 安装包自带、解包后却没放在生效位置的运行库先补上（res_boot.applocal_crt）：
        # AI 的技能脚本是自己起 soffice 的，不经本域的转换代码，所以每条会话启动时
        # 兜一次（幂等：放好了就只是看一眼文件在不在）
        _rb = _res_boot()
        if _rb is not None:
            try:
                _rb.applocal_crt("libreoffice", os.path.dirname(os.path.dirname(p["libreoffice"])))
            except Exception as e:      # 顺带的修复坏了，不能拖垮会话的环境注入
                log.warning("补放 LibreOffice 自带的运行库没做成：%s", e)
        # soffice.exe 是 GUI 子系统程序，输出经管道不一定拿得到，也可能不等转换
        # 结束就返回；soffice.com 才是控制台入口。装了资源包就有它（自审 E-1）
        com = os.path.join(os.path.dirname(p["libreoffice"]), "soffice.com")
        out["FC_LIBREOFFICE"] = com if os.path.isfile(com) else p["libreoffice"]
    url = backend if backend is not None else backend_url()
    if url:
        out["FC_BACKEND_URL"] = url
    if token:
        out["FC_DOC_TOKEN"] = token
    return out


# ---------------------------------------------------------------------
# 技能同步
# ---------------------------------------------------------------------

_LOCK = threading.Lock()
# 短路用：上次同步时的 (源根摘要, 目标根, 时刻)。源没变过、目标都还在、
# 距上次又不到 _SHORT_CIRCUIT_S 秒，就不再同步。给时间设上限是因为源码形态下
# 开发者可能就在运行期间改 skills/
_SHORT_CIRCUIT_S = 600
_LAST = {"src_sig": None, "target": None, "at": 0.0}
# 最近一次同步的状态，给 doc_tools_status 与设置页看
_STATUS = {"ts": 0.0, "target": "", "synced": [], "updated": [], "skipped": [],
           "disabled": [], "local_modified": [], "conflicts": [], "errors": {},
           # 升级迁移（见 _adopt_old_slot）：adopted = 旧的无前缀落点被认领到带前缀的
           # 落点；orphans = 旧落点被用户改过，留着没动
           "adopted": [], "orphans": []}


class SyncRefused(Exception):
    """测试进程没有指定落点，拒绝写用户真实的技能目录。

    AGENTS.md 权限铁律：未证明隔离生效，不得运行会写盘的验证。技能同步的
    落点走 expanduser，不受 app_state 的测试隔离机制管——测试里只要有人
    走到会话启动，就会往用户真实的 ~/.claude/skills 里写东西。所以在测试
    身份下必须显式给 FC_SKILLS_TARGET，否则一律拒绝。"""


def _targets_alive():
    """上次同步写出去的目录现在还在不在、还带着标记（短路的前提）。
    冲突的（用户自己的）和禁用的本来就不归我们写，不查。"""
    paths = _LAST.get("paths") or {}
    skip = set(_LAST.get("conflicts") or []) | set(_LAST.get("disabled") or [])
    for name, p in paths.items():
        if name in skip or name in (_LAST.get("errors") or {}):
            continue
        if not (os.path.isdir(p) and os.path.isfile(os.path.join(p, ".fc-builtin"))):
            return False
    return True


def _is_test_process():
    """本进程是不是测试身份。app_state 的自隔离一旦生效会给自己设
    FC_TEST_CHILD（血缘标记，传给所有后代进程），这里同一个口径。"""
    if os.environ.get("FC_TEST_CHILD") or os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    return bool(getattr(_st, "FC_TEST_ISOLATED", False))


def _skills_root():
    """同步的落点。

    1. 环境变量 FC_SKILLS_TARGET 有值就用它（只给测试用）；
    2. 否则是 ~/.claude/skills，与 src/skills_repo.py 的 _SKILLS_DIR 同口径。
    测试身份下走第 2 条一律拒绝（见 SyncRefused）。"""
    t = (os.environ.get("FC_SKILLS_TARGET") or "").strip()
    if t:
        return os.path.abspath(os.path.expanduser(t))
    if _is_test_process():
        raise SyncRefused(
            "测试进程未指定 FC_SKILLS_TARGET，拒绝写用户的技能目录")
    return os.path.join(os.path.expanduser("~"), ".claude", "skills")


def _sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_bytecode(rel):
    """Python 导入模块时写在源文件旁边的字节码缓存。它不是技能的内容：
    技能脚本被 AI 当库导入一次就会生成（2026-11-30 自审 R-1：原来把它算进
    内容，内置技能用过一次就被判成「用户改过」，从此永不更新）。"""
    return "/__pycache__/" in "/" + rel or rel.endswith(".pyc")


def _tree_digest(root):
    """整棵目录的摘要与逐文件摘要。

    返回 (整树摘要, {相对路径(正斜杠): 文件摘要})。逐文件摘要写进标记文件，
    用来判断用户后来改没改过。字节码缓存不计入（见 _is_bytecode）。"""
    files = {}
    for r, ds, fs in os.walk(root):
        ds.sort()
        ds[:] = [d for d in ds if d != "__pycache__"]
        for f in sorted(fs):
            full = os.path.join(r, f)
            rel = os.path.relpath(full, root).replace("\\", "/")
            if rel == ".fc-builtin":
                continue     # 标记文件本身不计入内容
            if _is_bytecode(rel):
                continue
            try:
                files[rel] = _sha_file(full)
            except OSError:
                continue
    h = hashlib.sha256()
    for rel in sorted(files):
        h.update(rel.encode("utf-8") + b"\0" + files[rel].encode("ascii") + b"\n")
    return h.hexdigest(), files


def _safe_skill_dir(name, parent):
    """技能目录名的白名单校验，复用 skills_repo 的那份（防路径逃逸）。"""
    skills_repo = _skills_repo()  # 直接 import，不走能力表——见 _skills_repo 上方
    if skills_repo is None:        # 技能仓库域不在：没有可复用的校验，按「不安全」处理
        return None
    return skills_repo._safe_skill_dir(name, parent)


def _read_marker(d):
    try:
        with open(os.path.join(d, ".fc-builtin"), encoding="utf-8") as f:
            m = json.load(f)
        return m if isinstance(m, dict) else None
    except Exception:
        return None


def _user_changed(dst, marker):
    """目标里的文件与标记里记的摘要对不上 = 用户改过。"""
    want = marker.get("files") if isinstance(marker.get("files"), dict) else None
    if not want:
        return True     # 标记里没有逐文件摘要：说不清，按改过处理，不覆盖
    got = {}
    for r, ds, fs in os.walk(dst):
        ds[:] = [d for d in ds if d != "__pycache__"]
        for f in fs:
            full = os.path.join(r, f)
            rel = os.path.relpath(full, dst).replace("\\", "/")
            if rel == ".fc-builtin" or _is_bytecode(rel):
                continue
            try:
                got[rel] = _sha_file(full)
            except OSError:
                return True
    return got != want


def _rewrite_skill_name(root, new_name):
    """把 root/SKILL.md 的 frontmatter `name:` 改成 new_name，返回新内容的 sha256。

    Claude Code **同时按目录名和 frontmatter 的 name 注册技能**（2026-12-01 实测：
    目录 zzz-probe、name=docx-viewer 时，两个名字都能被发现）。所以内置技能装成
    fc-docx 时，SKILL.md 的 name 也要改成 fc-docx，否则 AI 会话里会留一个旧的
    `docx` 名字指向内置版，和用户自己的 docx 撞名，反而不「优先」。

    没找到 name 行（或 SKILL.md 不存在）就原样不动，返回 None——调用方据此
    决定 files 摘要里这一项要不要换。这种情况下落点的逻辑名还是旧的（与用户的
    同名技能撞名），不能悄悄过去：打一条警告（对抗审：原来一声不出）。"""
    p = os.path.join(root, "SKILL.md")
    try:
        # 不做换行规范化（newline=""）：落点文件是源文件的拷贝，这里只改一行，别把
        # CRLF 文件整个改写成 LF（对抗审：原来文本模式读进来就已经是 LF 了）
        with open(p, encoding="utf-8", newline="") as f:
            txt = f.read()
    except OSError as e:
        log.warning("内置技能 %s 的 SKILL.md 读不了，frontmatter 的 name 没改成 %s（%s）", root, new_name, e)
        return None
    # 只改第一个 frontmatter 里的 name 行（文件头）。没有 frontmatter 就当无。
    lines = txt.split("\n")
    if not lines or lines[0].lstrip("\ufeff").strip() != "---":
        log.warning("内置技能 %s 的 SKILL.md 没有 frontmatter，name 没改成 %s", root, new_name)
        return None
    changed = False
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            break
        # 只认顶格的 name（^name 要求行首无缩进）：frontmatter 里顶格的行只可能是键，
        # 块标量的续行在合法 YAML 里必须缩进，不会被当成键
        if re.match(r"^name\s*:", lines[i]):
            # 保留这一行行尾的空白（CRLF 文件的 \r）：换成整行重写会把它丢掉，
            # 一个文件里就出现了混合行尾
            lines[i] = "name: " + new_name + lines[i][len(lines[i].rstrip()):]
            changed = True
            break
    if not changed:
        log.warning("内置技能 %s 的 SKILL.md 的 frontmatter 里没有 name 行，没改成 %s", root, new_name)
        return None
    new_txt = "\n".join(lines)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(new_txt)
    h = hashlib.sha256()
    h.update(new_txt.encode("utf-8"))
    return h.hexdigest()


def _install_tree(src, dst, marker_obj, files=None, frontmatter_name=None):
    """事务化落位：先写到临时目录，全部成功后再换到正式位置。

    旧目录先改名备份；换不上就把旧的搬回去。参照 skills_repo._install_locked。
    给了 files（源目录的逐文件摘要）时，换完再复核一遍：刚写进去的文件少了
    就撤回这次替换（2026-11-30 自审 R-7——文件被杀毒软件隔离时，原来的做法
    是照记成功，下一次同步发现少文件就判成「用户改过」，从此不再修复）。

    frontmatter_name：非空时把落点 SKILL.md 的 frontmatter `name` 改成它
    （内置技能装成 fc-docx 这类带前缀的名字时用，见 _rewrite_skill_name）。
    改写后的 SKILL.md 摘要要同步进 files 与 marker，否则复核会判「少了/不一致」。
    """
    sr = _skills_repo()      # 直接 import，不走能力表——见 _skills_repo 上方
    if sr is None:
        raise RuntimeError("内置技能落不了位：harness 域（skills_repo）不可用")
    _replace_retry = sr._replace_retry
    tmp = "%s.fc-tmp-%d-%d" % (dst, os.getpid(), threading.get_ident())
    shutil.rmtree(tmp, ignore_errors=True)
    old = None
    placed = False
    try:
        # 不带字节码缓存：源目录里可能留着开发机生成的 __pycache__。
        # copy_function 显式按名字取：copytree 的默认值在它定义时就绑死了，测试要
        # 替换复制函数（模拟「复制到一半失败」）只能从这里进去
        shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                        copy_function=shutil.copy2)
        if frontmatter_name:
            new_sha = _rewrite_skill_name(tmp, frontmatter_name)
            if new_sha and isinstance(files, dict) and "SKILL.md" in files:
                # files/marker.files 都改成**落点实际内容**（改写后的），供
                # _user_changed 复核对得上；但 marker.src_hash 保留**源摘要**，
                # sync 循环据此判「源有没有更新」。两者分开，否则改写后永远不等，
                # 每次同步都当成源变了重装一遍（2026-12-01 实测）。
                files = dict(files)
                files["SKILL.md"] = new_sha
                if isinstance(marker_obj, dict):
                    marker_obj = dict(marker_obj)
                    marker_obj["files"] = dict(marker_obj.get("files") or files)
                    marker_obj["files"]["SKILL.md"] = new_sha
                    # marker.hash 是落点内容的整树摘要（_user_changed 用不到它，
                    # 但保留语义一致）：按落点 files 重算
                    h = hashlib.sha256()
                    for rel in sorted(files):
                        h.update(rel.encode("utf-8") + b"\0" +
                                 files[rel].encode("ascii") + b"\n")
                    marker_obj["hash"] = h.hexdigest()
        with open(os.path.join(tmp, ".fc-builtin"), "w",
                  encoding="utf-8", newline="\n") as f:
            json.dump(marker_obj, f, ensure_ascii=False, indent=2)
        if os.path.isdir(dst):
            old = "%s.fc-old-%d-%d" % (dst, os.getpid(), threading.get_ident())
            shutil.rmtree(old, ignore_errors=True)
            _replace_retry(dst, old)
        _replace_retry(tmp, dst)
        placed = True
        if files is not None:
            got = _tree_digest(dst)[1]
            if got != files:
                shutil.rmtree(dst, ignore_errors=True)
                placed = False
                raise RuntimeError("落位后复核不一致：%d 个文件里只找到 %d 个（可能被杀毒软件隔离了）"
                                   % (len(files), len(got)))
    except Exception as e:
        # 失败不留半截：临时目录删掉，旧目录搬回原位
        shutil.rmtree(tmp, ignore_errors=True)
        if placed:
            shutil.rmtree(dst, ignore_errors=True)
            placed = False
        if old and os.path.isdir(old) and not os.path.isdir(dst):
            try:
                _replace_retry(old, dst)       # 与正向换名同样带回滚重试（自审 R-6）
            except Exception:
                # 搬不回去：旧的留在 .fc-old-* 里当取证，**不能删**。把位置说出来
                raise RuntimeError("%s: %s（换不上新的，旧的留在 %s，可手动找回）"
                                   % (type(e).__name__, e, old))
        raise
    finally:
        # 只有正式位置上已经有东西（新内容就位，或旧的已搬回）才清备份。
        # 无条件删的话，上面「搬不回去」的分支会把用户原有的技能目录删掉。
        if old and os.path.isdir(old) and os.path.isdir(dst):
            shutil.rmtree(old, ignore_errors=True)


def sweep_leftovers(target):
    """清掉上次同步被中断留下的目录（2026-11-30 自审 R-6）。

    只认直接在落点之下、名字是「内置技能名 + .fc-tmp-…」或「… + .fc-old-…」
    的普通目录：
      .fc-tmp-*  是写到一半的新内容，一律删；
      .fc-old-*  是被换下来的旧副本，只在正式位置已经有内容时才删。
    别的一概不碰。"""
    removed = []
    try:
        names = os.listdir(target)
    except OSError:
        return removed
    for name in BUILTIN_SKILLS:
        iname = install_name(name)
        # 改名之前留下的残留用的是无前缀的名字（docx.fc-old-…）：一起清。对抗审：原来
        # 只认带前缀的，上一版中断留下的目录从此没人管，还会被技能仓库页列成一个
        # 叫「docx.fc-old-1234」的技能。「正式位置」一律看带前缀的新落点
        for prefix in sorted({iname, name}):
            for kind in (".fc-tmp-", ".fc-old-"):
                for entry in names:
                    if not entry.startswith(prefix + kind):
                        continue
                    p = _safe_skill_dir(entry, target)
                    if not p or os.path.islink(p) or not os.path.isdir(p):
                        continue
                    if kind == ".fc-old-" and not os.path.isdir(
                            _safe_skill_dir(iname, target) or ""):
                        continue        # 正式位置是空的：旧副本是仅存的一份，留着
                    shutil.rmtree(p, ignore_errors=True)
                    removed.append(entry)
    return removed


def _ours_unmodified(d, name):
    """目录 d 是不是「本工具给技能 name 装的、而且没被用户改过」的落点。

    连接点、符号链接一律不算——那是用户建的东西，哪怕它指向的正是本工具装的一份。
    返回 (是不是, 不是的原因)。"""
    if os.path.islink(d) or (hasattr(os.path, "isjunction") and os.path.isjunction(d)):
        return False, "link"
    marker = _read_marker(d)
    if not marker or marker.get("tool") != "前端控制台" or marker.get("skill") != name:
        return False, "foreign"       # 没有本工具的标记：用户自己的，或别的工具装的
    if _user_changed(d, marker):
        return False, "modified"      # 用户在它上面改过
    return True, ""


def _adopt_old_slot(name, iname, target, res):
    """升级迁移：把改名之前装在无前缀名字下的内置技能认领到带前缀的落点。

    2026-12-01 内置技能改成带 fc- 前缀落位（见 install_name）。在那之前本工具把它们装在
    docx、pdf… 这样的名字下——那些目录带着本工具的标记，是本工具装的，不是用户的。
    改名之后同步只看新落点，旧目录从此不再更新，成了孤儿：AI 会话里同时有旧的 docx
    和新的 fc-docx，旧的还是过时内容；用户之前对它点的「禁用」（<名字>.disabled）也
    不再被认出来（对抗审）。这里在安装新落点**之前**先处理旧目录，只动本工具装的、
    没被用户改过的：
      · 新落点还没有  → 旧目录（或它的 .disabled）改名成新落点，随后照常同步：内容
        旧就更新，是 .disabled 就保持禁用。记 adopted
      · 新落点已经有了 → 旧目录是上次留下的孤儿，清掉
      · 用户自己的（没有本工具的标记）、被用户改过的、是连接点的 → 一概不碰；改过的
        记进 orphans，让状态里看得到
    """
    old = _safe_skill_dir(name, target)
    new = _safe_skill_dir(iname, target)
    if not old or not new or os.path.normcase(old) == os.path.normcase(new):
        return
    for suffix in ("", ".disabled"):
        o, n = old + suffix, new + suffix
        if not os.path.isdir(o):
            continue                    # 没有旧的（目标已经没了的连接点也算没有）
        ok, why = _ours_unmodified(o, name)
        if not ok:
            if why == "modified":
                res["orphans"].append(name)    # 用户改过旧目录：留着不动，但要说出来
            continue
        if os.path.lexists(n):
            shutil.rmtree(o, ignore_errors=True)
            log.info("内置技能 %s 的旧落点 %s 是本工具装的、没被改过，新落点已有，已清掉", name, o)
            continue
        # 换名撞上索引器 / 安全软件短暂占用时带上界等（同 _install_tree，经 skills_repo）
        _sr = _skills_repo()
        if not _sr:
            res["errors"][name] = "旧落点认领不了：harness 域（skills_repo）不可用"
            continue
        try:
            _sr._replace_retry(o, n, op=os.rename)
        except OSError as e:
            res["errors"][name] = "旧落点改不到 %s：%s" % (n, e)
            continue
        res["adopted"].append(name)
        log.info("内置技能 %s 的旧落点已认领到 %s", name, n)


def sync_skills(target_root=None, src_root=None):
    """把内置技能同步到 AI 能发现的位置（设计 6.11.4）。

    每个技能单独走一遍，目标目录的五种情况：
      不存在                                同步
      有标记，内容与上次一致                 跳过
      有标记，源更新了，目标没被改           替换
      有标记，但目标里的文件被用户改过        不覆盖，记 local_modified
      没有标记（用户自己的同名技能）          不覆盖，记 conflicts
    另有一种：用户禁用过（目录被改成了 <名字>.disabled）——不重新建一份，
    记 disabled。用户禁用过的技能不会被重新启用。

    落点名：生产技能与 AI 浏览器说明带 fc- 前缀（见 install_name），上表的「目标
    目录」说的是带前缀的新落点。改名之前本工具装在无前缀名字下的那份，在装新落点
    之前先由 _adopt_old_slot 处理（只认领本工具装的、没被用户改过的），结果记
    adopted / orphans。

    **返回值里带实际写入的路径**（target 与每个技能的 dst）。测试据此断言
    落点在临时目录下，而不是看测试脚本里设的环境变量。

    进程内加锁，并做短路：源目录没变过、上一次又成功过，就不再同步。
    短路之前先看一眼上次写出去的目录还在不在——用户删掉某个技能目录之后，
    同一个进程里再同步要把它补回来（2026-11-30 自审 R-4：原来只看源摘要，
    删了要等 worker 重启才重建）。
    """
    src = os.path.abspath(src_root or skills_src_dir())
    with _LOCK:
        target = (os.path.abspath(os.path.expanduser(str(target_root)))
                  if target_root else _skills_root())
        res = {"target": target, "src": src, "synced": [], "updated": [],
               "skipped": [], "disabled": [], "local_modified": [],
               "conflicts": [], "errors": {}, "paths": {},
               "relinked": [], "short_circuited": False,
               "adopted": [], "orphans": []}
        if not os.path.isdir(src):
            res["errors"]["*"] = "内置技能目录不存在：%s" % src
            _record(res)
            return res
        sig = _tree_digest(src)[0]
        same = (_LAST.get("src_sig") == sig and _LAST.get("target") == target
                and not _LAST.get("errors")
                and time.time() - (_LAST.get("at") or 0) < _SHORT_CIRCUIT_S
                and _targets_alive())
        if same:
            # 短路也要把「写到了哪、上次是什么结果」原样带回，返回值的形状和
            # 真同步时一致——调用方（测试、设置页的状态）不能因为短路就拿不到路径
            for k in ("synced", "updated", "skipped", "disabled", "local_modified",
                      "conflicts", "adopted", "orphans"):
                res[k] = list(_LAST.get(k) or [])
            res["paths"] = dict(_LAST.get("paths") or {})
            res["short_circuited"] = True
            return res
        os.makedirs(target, exist_ok=True)
        swept = sweep_leftovers(target)
        if swept:
            log.info("清掉上次同步被中断留下的目录：%s", "、".join(swept))
        for name in BUILTIN_SKILLS:
            s = os.path.join(src, name)
            # 落点名带前缀（fc-docx），与用户同名技能并存、不冲突（见 install_name）。
            iname = install_name(name)
            if iname != name:
                # 改名之前本工具装在无前缀的名字下：先认领到新落点，再往下同步
                # （见 _adopt_old_slot）。只动本工具装的、没被用户改过的
                _adopt_old_slot(name, iname, target, res)
            dst = _safe_skill_dir(iname, target)
            if not dst:
                # 落点解析到了技能根之外。若那是因为落点上有个**悬空**的连接点
                # （指向的位置早已不存在，2026-11-30 用户机器实锤：四个内置技能
                # 被这种链接卡住、同步不出去），摘掉链接本身再按「不存在」重装。
                # 只对干净的技能名动手；链接的目标还在的，_drop_dangling_link 不碰
                _sr = _skills_repo()     # 直接 import，不走能力表——见 _skills_repo 上方
                if _sr and _sr._plain_skill_name(iname) and _sr._drop_dangling_link(os.path.join(target, iname)):
                    res["relinked"].append(name)
                    log.info("内置技能 %s 的落点原来是个失效的连接点，已摘掉换成内置技能（落点 %s）",
                             name, os.path.join(target, iname))
                    dst = _safe_skill_dir(iname, target)
            if not dst:
                _sr = _skills_repo()     # 直接 import，不走能力表——见 _skills_repo 上方
                res["errors"][name] = (_sr._why_skill_name_rejected(iname, target) if _sr
                                       else "技能仓库不可用（harness 域未安装），无处落技能")
                continue
            res["paths"][name] = dst
            if not os.path.isdir(s):
                res["errors"][name] = "源目录缺 %s" % name
                continue
            # frontmatter name 也跟着改：Claude Code 同时按目录名和 name 注册，
            # 只改目录名会留一个旧的逻辑名指向内置版（见 _rewrite_skill_name）。
            fm_name = iname if iname != name else None
            if os.path.isdir(dst):
                marker = _read_marker(dst)
                if marker is None:
                    res["conflicts"].append(name)      # 用户自己的同名技能
                    continue
                sig_src, files = _tree_digest(s)
                changed = _user_changed(dst, marker)
                # marker.src_hash 是**源摘要**（不含落点改名影响），据此判源更新；
                # 老 marker 没有 src_hash 时退回比 hash（保持向后兼容）
                src_same = (marker.get("src_hash") or marker.get("hash")) == sig_src
                if src_same and not changed:
                    res["skipped"].append(name)
                    continue
                if changed:
                    res["local_modified"].append(name)  # 不覆盖用户改过的
                    continue
                action = "updated"
            else:
                dis = _safe_skill_dir(iname + ".disabled", target)
                if dis and os.path.isdir(dis):
                    res["disabled"].append(name)        # 用户禁用过
                    continue
                sig_src, files = _tree_digest(s)
                action = "synced"
            try:
                _install_tree(s, dst, {
                    "tool": "前端控制台", "skill": name, "hash": sig_src,
                    "src_hash": sig_src,          # 源摘要：判「源更新没」用它
                    "files": files,
                    "synced_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }, files, frontmatter_name=fm_name)
                res[action].append(name)
            except Exception as e:
                res["errors"][name] = "%s: %s" % (type(e).__name__, e)
        _LAST.update(src_sig=sig, target=target, at=time.time(),
                     errors=res["errors"], synced=res["synced"],
                     updated=res["updated"], skipped=res["skipped"],
                     disabled=res["disabled"], local_modified=res["local_modified"],
                     conflicts=res["conflicts"], paths=dict(res["paths"]),
                     adopted=res["adopted"], orphans=res["orphans"])
        _record(res)
        return res


def _record(res):
    _STATUS.update(ts=time.time(), target=res.get("target") or "",
                   synced=res.get("synced") or [], updated=res.get("updated") or [],
                   skipped=res.get("skipped") or [],
                   disabled=res.get("disabled") or [],
                   local_modified=res.get("local_modified") or [],
                   conflicts=res.get("conflicts") or [],
                   adopted=res.get("adopted") or [], orphans=res.get("orphans") or [],
                   errors=dict(res.get("errors") or {}))


def sync_status():
    """最近一次同步的状态（给 doc_tools_status 与设置页用）。

    各列表里的名字是**源名**（docx）；names 给出它在用户技能目录里的落点名
    （fc-docx）——对 AI 和用户说话要用落点名，那是他们在技能列表里看得到的名字
    （对抗审：原来状态文案说「内置技能 docx 被本地修改」，AI 去 ~/.claude/skills/
    找 docx，找到的是用户自己的那份）。"""
    with _LOCK:
        d = dict(_STATUS)
    d["builtin"] = list(BUILTIN_SKILLS)
    d["names"] = {n: install_name(n) for n in BUILTIN_SKILLS}
    d["src"] = skills_src_dir()
    return d


def reset_sync_cache():
    """清掉短路上记。测试之间用；正式运行不需要。"""
    with _LOCK:
        _LAST.clear()
