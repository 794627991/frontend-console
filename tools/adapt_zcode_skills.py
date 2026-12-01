#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 ZCode 的文档技能适配到前端控制台（设计文档 6.11.3）。

只做**机械的**那一部分：删文件、按规则表替换、重写三个检测脚本。涉及语义
的改写（各 SKILL.md 的引用节与安装节、面板说明、三个渲染脚本与 pdf.py）是
手工做的，这里不碰。

用法：
    python tools/adapt_zcode_skills.py              # 执行
    python tools/adapt_zcode_skills.py --dry-run    # 只统计，不写盘
    python tools/adapt_zcode_skills.py --report     # 替换后只报残留

脚本不联网、不安装任何东西，只改 skills/ 目录里的文本文件。

**现在不要重跑它。** 它只在第一次引入上游技能时用了一次；之后 skills/ 里进了
大量手工修改（解释器不回退、技能根变量改 FC_SKILLS_DIR、字体、品牌、截图、
网络字体、面板说明……见 skills/THIRD-PARTY-NOTICES.md）。重跑会把三个
env_check.sh 整个重写、对已经手改过的文档再跑一遍术语替换，把那些修改冲掉。
要改 env_check.sh，改本文件里的模板，再用 env_check_text() 单独重新生成那三个
脚本。将来升级上游时再整套重做，并重新过了一遍手工修改的清单。

【未决 U03】KaTeX 的 CDN 注入代码保留，加载不上时告警（公式按原文显示）。

来源：zai-org/ZCode v4.0.0（提交 a4b44451）的
    resources/glm/packages/{documents,pdf,spreadsheets,presentations}-plugin/skills/
许可 Apache-2.0，见 skills/THIRD-PARTY-NOTICES.md。
"""
import argparse
import io
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILLS = os.path.join(ROOT, "skills")

# ---------------------------------------------------------------------
# 一、删除：属于被剔除路线的文件
# ---------------------------------------------------------------------
# D13：LaTeX 的学术论文路线整体不要。A12：不自行联网安装——纯安装脚本整份
# 删除（设计写的是「保留检测、去掉自动安装」，这里做了调整：这几个脚本去掉
# 安装后只剩与 env_check.sh 重复的前置检查，没有独立价值，检测的权威入口是
# AI 工具 doc_tools_status 与各技能的 env_check.sh）。
REMOVE = [
    "pdf/briefs/academic.md",                       # D13
    "pdf/references/resume-academic.tex",           # D13
    "pdf/references/resume-altacv.tex",             # D13
    "docx/setup.sh",                                # A12
    "xlsx/setup.sh",                                # A12
    "pdf/scripts/setup.sh",                         # A12
    "docx/env_setup/setup_windows.ps1",             # A12
    "pdf/env_setup/setup_windows.ps1",              # A12
    "xlsx/env_setup/setup_windows.ps1",             # A12
    "docx/env_setup/setup_mac_linux.sh",            # A12 + U04（非 Windows 指引）
    "pdf/env_setup/setup_mac_linux.sh",             # A12 + U04
    "xlsx/env_setup/setup_mac_linux.sh",            # A12 + U04
]

# ---------------------------------------------------------------------
# 二、替换：规则表（按顺序执行；count 记进 THIRD-PARTY-NOTICES.md）
# ---------------------------------------------------------------------
# 启动器的路径写法有五种，先处理带路径的，再收尾纯名字的
RULES = [
    # LibreOffice 启动器：各技能目录之外的 _shared/，位置由 FC_SKILLS_DIR 给出
    (r"\$\{?(\w+)_SKILL_DIR\}?/\.\./\.\./scripts/zcode_libreoffice\.py",
     r"${FC_SKILLS_DIR}/_shared/fc_libreoffice.py",
     "启动器路径（$X_SKILL_DIR/../../scripts/…）"),
    (r"\$_LO_PLUGIN_DIR/scripts/zcode_libreoffice\.py",
     r"$FC_SKILLS_DIR/_shared/fc_libreoffice.py",
     "启动器路径（$_LO_PLUGIN_DIR/scripts/…）"),
    (r"\.\./\.\./\.\./scripts/zcode_libreoffice\.py",
     r"_shared/fc_libreoffice.py",
     "启动器路径（../../../scripts/…）"),
    (r"scripts/zcode_libreoffice\.py", r"_shared/fc_libreoffice.py",
     "启动器路径（scripts/…）"),
    (r"zcode_libreoffice", r"fc_libreoffice", "启动器模块名"),
    # 解释器入口（D08：运行时随安装包自带，专用入口名 fc-python）
    (r"zcode-python", r"fc-python", "Python 入口名"),
    # 「运行时在不在」的判据
    (r"ZCODE_PREINSTALLED_TOOLS_AVAILABLE", r"FC_DOC_ENV", "运行时就绪环境变量"),
    # 上游的 soffice 入口 shim（zcode-soffice）在本工具里没有对应物：受管版本直接读
    # FC_LIBREOFFICE 给的绝对路径（见 _shared/fc_libreoffice.py）。2026-11-30 自审 E-9：
    # 原先把它换成一个不存在的名字 fc-soffice，现在不替换——留着是为了让 --report
    # 的残留统计能看见它，由手工改写决定怎么说。
    (r"zcode-libreoffice-", r"fc-libreoffice-", "隔离配置目录前缀"),
    (r"Standard\.ZCode\.RecalculateAndSave", r"Standard.FcDoc.RecalculateAndSave",
     "重算公式宏名"),
    (r"Standard/ZCode\.xba", r"Standard/FcDoc.xba", "宏模板文件名"),
    (r'script:name="ZCode"', 'script:name="FcDoc"', "宏模块名"),
    (r'library:name="ZCode"', 'library:name="FcDoc"', "宏库清单元素名"),
    (r"__ZCODE_INPUT_URI__", r"__FC_INPUT_URI__", "宏占位符（输入）"),
    (r"__ZCODE_RECEIPT_URI__", r"__FC_RECEIPT_URI__", "宏占位符（回执）"),
    # 解释器入口不回退（2026-11-30 用户裁定，自审 F-9）：上游写的是
    # "$(command -v zcode-python || command -v python3)"，上面第一条规则只换了名字。
    # 运行时没就绪时回退到系统的 python3 会落到另一套库上，错在别处才冒出来；
    # 入口找不到就让它直接报找不到。三种写法：命令里、Markdown 表格里（\|\|）、
    # Python 字符串里（\"）。
    (re.escape('"$(command -v fc-python || command -v python3)"'), "fc-python",
     "解释器入口去回退"),
    (re.escape('"$(command -v fc-python \\|\\| command -v python3)"'), "fc-python",
     "解释器入口去回退（表格写法）"),
    (re.escape('\\"$(command -v fc-python || command -v python3)\\"'), "fc-python",
     "解释器入口去回退（Python 字符串写法）"),
]

# 文本文件的扩展名（二进制不动）
TEXT_EXT = (".md", ".txt", ".py", ".js", ".sh", ".ps1", ".json", ".xba", ".xlb",
            ".xcu", ".xml", ".csv", ".yaml", ".yml", ".toml")


def _walk():
    for r, ds, fs in os.walk(SKILLS):
        ds.sort()
        if "__pycache__" in ds:
            ds.remove("__pycache__")
        for f in sorted(fs):
            yield os.path.join(r, f)


def _read(p):
    b = open(p, "rb").read()
    crlf = b"\r\n" in b
    try:
        return b.decode("utf-8"), crlf
    except UnicodeDecodeError:
        return None, crlf


def _write(p, text, crlf):
    if crlf:
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    with open(p, "wb") as f:
        f.write(text.encode("utf-8"))


# ---------------------------------------------------------------------
# 三、三个检测脚本：保留检测，去掉自动安装
# ---------------------------------------------------------------------
ENV_CHECK = r'''#!/usr/bin/env bash
# 环境检测（只检查、不安装）。Exit 0 = 全部就绪，exit 1 = 有缺项。
# 用法：source env_check.sh        （把 FONT_DIR 导出到当前 shell）
#    或：bash env_check.sh [--quiet]
#
# 改动（相对上游原版）：用户决策 A12——不自行联网安装。缺项时只报告，
# 由 AI 告诉用户缺哪项并指向「设置 → 外部依赖安装」。完整的就绪状态用 AI
# 工具 doc_tools_status 查，比这个脚本更全（它还看 qpdf、Pandoc、Poppler）。
#
# 2026-11-30 用户裁定：技能根目录由工具注入的 FC_SKILLS_DIR 给出，脚本不再
# 定义并导出 <SK>_SKILL_DIR；解释器入口只认 fc-python，不回退到系统的 python3
# （嵌入式解释器与系统的是两套库，回退过去库对不上，错在别处才冒出来）。
QUIET=false; [ "${{1:-}}" = "--quiet" ] && QUIET=true
FAIL=0
check() {{ local desc="$1"; shift; if ! "$@" &>/dev/null; then $QUIET || echo "MISSING: $desc"; FAIL=1; fi; }}
optional() {{ local desc="$1"; shift; if ! "$@" &>/dev/null; then $QUIET || echo "optional MISSING: $desc"; fi; }}
# 统一入口报告受管故障和系统回退；无可用程序时给安装指引，由用户决定。
required_on_demand() {{
    local result
    if result=$("$PY" "$1" check 2>&1); then
        $QUIET || echo "on-demand OK: LibreOffice — $result"
    else
        $QUIET || echo "$result"
    fi
}}
# 中文正文要一种可嵌入的黑体或宋体。有 fc-list 的系统按语言查；Windows 没有
# fc-list（上游脚本因此整段跳过），改看系统字体目录里有没有常见的中文字体文件。
check_cjk_font() {{
    local f
    if command -v fc-list &>/dev/null; then
        fc-list :lang=zh 2>/dev/null | grep -qi "noto\|simhei\|simsun\|songti\|heiti\|wenquanyi\|yahei\|kai" \
            || {{ $QUIET || echo "MISSING: CJK fonts"; return 1; }}
        return 0
    fi
    for f in simhei.ttf msyh.ttc msyh.ttf simsun.ttc simkai.ttf; do
        [ -e "$FONT_DIR/$f" ] && return 0
    done
    $QUIET || echo "MISSING: CJK fonts（$FONT_DIR 里没有 simhei / msyh / simsun / simkai）"
    return 1
}}

_ENV_CHECK_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]:-$0}}")" && pwd)"

case "$(uname -s)" in
    Darwin*) FONT_DIR="${{HOME}}/Library/Fonts" ;;
    MINGW*|MSYS*|CYGWIN*) FONT_DIR="${{WINDIR:-C:\\Windows}}\\Fonts" ;;   # Windows（Git Bash）
    *) FONT_DIR="/usr/share/fonts" ;;
esac
export FONT_DIR

{BODY}
# ── ON-DEMAND but NOT substitutable: {DEMAND} (LibreOffice/soffice) ──
# 启动器是各技能共享的，在 <FC_SKILLS_DIR>/_shared 下。没有 FC_SKILLS_DIR
# （不是在工具的 AI 会话里运行）时按仓库源目录的布局找。
FC_SHARED="${{FC_SKILLS_DIR:-$(cd "$_ENV_CHECK_DIR/../.." && pwd)}}/_shared"
required_on_demand "$FC_SHARED/fc_libreoffice.py"

$QUIET || echo "FONT_DIR=$FONT_DIR"
if [ "$FAIL" -ne 0 ] && ! $QUIET; then
    echo
    echo "本工具不自行联网安装。请把上面缺的项告诉用户："
    echo "  · 文档运行时（fc-python）和它带的库随前端控制台提供：源码形态下到「设置 → 外部依赖安装」制作；"
    echo "    安装包形态下缺了说明安装包不完整，请用户重新安装前端控制台"
    echo "  · LibreOffice、Node.js 是可选项，请用户到「设置 → 外部依赖安装」查看后安装"
fi
return $FAIL 2>/dev/null || exit $FAIL
'''

# 三个检测脚本开头的同一段：找到运行时入口。只认 fc-python（2026-11-30 用户裁定，
# 不回退到系统的 python3）。找不到就是运行时不完整。补法按形态分（2026-12-01 更正：
# a713 之后源码形态下设置页能制作它了，再说「设置页装不了」在调试机上是错的）：
# 调试机（源码形态）到设置页制作；安装包形态缺了是安装包不完整。拿不准时让 AI
# 用 doc_tools_status 查——它按形态给出「怎么补」。
PY_SETUP = '''PY="$(command -v fc-python 2>/dev/null)" || PY=""
if [ -z "$PY" ]; then
    echo "MISSING: 文档运行时（fc-python）不在 PATH 上。"
    echo "        它随前端控制台提供：源码形态下到「设置 → 外部依赖安装」制作；"
    echo "        安装包形态下缺了说明安装包不完整，请用户重新安装前端控制台"
    return 1 2>/dev/null || exit 1
fi
'''

ENV_CHECK_BODY = {
    "DOCX": ('.doc→.docx / DOCX→PDF / visual check', PY_SETUP + '''
check "node"        command -v node
check "fc-python"   command -v "$PY"
check "defusedxml"  "$PY" -c "import defusedxml"

check_cjk_font || FAIL=1
'''),
    "PDF": ('Office→PDF', PY_SETUP + '''
# ── CORE (required): Python + ReportLab/pypdf toolchain + CJK font ──
check "fc-python"   command -v "$PY"
check "pikepdf"    "$PY" -c "import pikepdf"
check "pdfplumber" "$PY" -c "import pdfplumber"
check "pypdf"      "$PY" -c "import pypdf"
check "reportlab"  "$PY" -c "import reportlab"
check "PyMuPDF"    "$PY" -c "import fitz"

check_cjk_font || FAIL=1

# ── OPTIONAL: Creative/HTML pipeline (Node only) ──
# 网页转 PDF 走工具自带的渲染引擎（用户决策 D14），不用另装浏览器
optional "node (Creative / poster / HTML→PDF 路线需要)" command -v node
'''),
    # .csv→.xlsx 用预置的 pandas 就能做，不依赖 LibreOffice（2026-11-30 自审 F-14）
    "XLSX": ('recalc / .xlsx→PDF', PY_SETUP + '''
check "fc-python"    command -v "$PY"
check "openpyxl"    "$PY" -c "import openpyxl"
check "xlsxwriter"  "$PY" -c "import xlsxwriter"

check_cjk_font || FAIL=1
'''),
}



def env_check_text(sk):
    demand, body = ENV_CHECK_BODY[sk]
    # 模板用 {{ }} 写 bash 的花括号，是为了让占位替换时看得清；这里还原成单括号
    return (ENV_CHECK.replace("{SK}", sk).replace("{DEMAND}", demand)
            .replace("{BODY}", body.rstrip("\n"))
            .replace("{{", "{").replace("}}", "}"))


# ---------------------------------------------------------------------
# 三之二、pdf 技能文档：删 LaTeX 排版路线，渲染引擎的名称按语义等价替换
# ---------------------------------------------------------------------
# 只对 skills/pdf/ 下的 .md 生效。D13：学术论文的 LaTeX 排版路线整体不要。
# D14：渲染走工具自带的网页引擎，文档里所有 Playwright 的说法换成它。
#
# 不动的地方（有意保留）：docx 技能里的「LaTeX 语法」说的是数学公式的记法
# （内部转成 Word 的公式对象），不是 LaTeX 排版路线，清掉会让参考失真。
# 所以 AC-4.9 的 latex 检查对 docx/references/math-formulas.md 等文件不适用。

# 标题含这些词的小节整节删除（到下一个标题为止）
_LATEX_HEADING = re.compile(
    r"^#{3,4} .*\b(LaTeX|Tectonic|TikZ)\b|^#{3,4} .*Academic Pipeline", re.I)
_LATEX_BLOCK = re.compile(r"^```latex\b.*?^```\s*$", re.S | re.M)

TERM_RULES = [
    (r"HTML ?/ ?Playwright ?/ ?Chromium", "HTML"),
    (r"Playwright ?/ ?Chromium", "the built-in web engine"),
    (r"Playwright ?\+ ?Chromium", "the built-in web engine"),
    (r"Playwright ?/ ?HTML", "HTML"),
    (r"Playwright-HTML", "HTML"),
    (r"Playwright HTML/CSS", "HTML/CSS"),
    (r"Playwright HTML [Rr]oute", "HTML route"),
    (r"Playwright PDF CSS Blacklist", "HTML→PDF CSS Blacklist"),
    (r"Playwright PDF default margin", "HTML→PDF default margin"),
    (r"Playwright PDF consequence", "HTML→PDF consequence"),
    (r"Playwright PDF rendering", "HTML→PDF rendering"),
    (r"Playwright PDFs", "HTML→PDF output"),
    (r"Playwright PDF", "HTML→PDF"),
    (r"Playwright ?\+ ?CSS", "HTML/CSS"),
    (r"Playwright-rendered", "HTML-rendered"),
    (r"Playwright’s `page\.pdf\(\)`", "The engine’s `page.pdf()`"),
    (r"Playwright's `page\.pdf\(\)`", "The engine's `page.pdf()`"),
    (r"Playwright’s sub-pixel rounding", "The engine’s sub-pixel rounding"),
    (r"Playwright's sub-pixel rounding", "The engine's sub-pixel rounding"),
    (r"Playwright sub-pixel rounding", "The print engine's sub-pixel rounding"),
    (r"Playwright's PDF renderer", "the engine's PDF renderer"),
    (r"Playwright shrinks", "the print engine shrinks"),
    (r"Playwright shrink", "print-engine shrink"),
    (r"Playwright paginate", "the print engine paginate"),
    (r"Playwright resolves", "The print engine resolves"),
    (r"Playwright preflight", "rendering preflight"),
    (r"Hand-Written Playwright", "Hand-Written Rendering"),
    (r"Python Playwright scripts", "rendering scripts"),
    (r"via Playwright\b", "via the built-in engine"),
    (r"for Playwright\b", "for HTML→PDF"),
    (r"\(Playwright\)", "(HTML)"),
    (r"any Playwright `page\.pdf\(\)`", "any HTML→PDF"),
    (r"Playwright `page\.pdf", "the engine's `page.pdf"),
    (r"Playwright", "the built-in web engine"),
    (r"Chromium's PDF library", "its own PDF library"),
    (r"Chromium engine", "built-in web engine"),
    (r"Chromium", "the built-in web engine"),
]

# 资产表里标注适用路线的地方：学术路线没了。「Report + Academic」是两条并列的
# 说明，学术没了只剩 Report；「Report, Creative, Academic」是三条都适用，剩两条
ROUTE_GROUPS = [
    ("Report + Creative + Academic", "Report, Creative"),
    ("Report, Creative, Academic", "Report, Creative"),
    ("Report/Creative/Academic", "Report/Creative"),
    ("Report + Academic", "Report"),
    ("Report/Academic", "Report"),
]


def rewrite_pdf_docs(dry_run=False):
    """对 skills/pdf/ 下的文档：删 LaTeX 小节与代码块，替换渲染引擎的名称。
    返回 {文件: (删掉的小节数, 删掉的代码块数, 术语替换次数)}。"""
    out = {}
    base = os.path.join(SKILLS, "pdf")
    for r, _ds, fs in os.walk(base):
        for f in sorted(fs):
            if not f.endswith(".md"):
                continue
            p = os.path.join(r, f)
            text, crlf = _read(p)
            if text is None:
                continue
            new = text.replace("\r\n", "\n")
            # ① 删小节
            cut = 0
            lines = new.split("\n")
            keep, i = [], 0
            while i < len(lines):
                if _LATEX_HEADING.search(lines[i]):
                    lvl = len(lines[i]) - len(lines[i].lstrip("#"))
                    j = i + 1
                    while j < len(lines):
                        m = re.match(r"^(#{1,6}) ", lines[j])
                        if m and len(m.group(1)) <= lvl:
                            break
                        j += 1
                    cut += 1
                    i = j
                    continue
                keep.append(lines[i])
                i += 1
            new = "\n".join(keep)
            # ② 删 ```latex 代码块，连同紧挨在它上面的「LaTeX equivalent」行
            new, blocks = _LATEX_BLOCK.subn("", new)
            new, _n2 = re.subn(r"^\*\*LaTeX equivalent:\*\*\n", "", new, flags=re.M)
            # ③ 术语
            hits = 0
            for rx, rep in TERM_RULES:
                new, n = re.subn(rx, rep, new)
                hits += n
            # 资产表里标注适用路线的地方（见 ROUTE_GROUPS）
            for g, rep in ROUTE_GROUPS:
                hits += new.count(g)
                new = new.replace(g, rep)
            if new != text and not dry_run:
                _write(p, new, crlf)
            if cut or blocks or hits:
                out[os.path.relpath(p, SKILLS).replace("\\", "/")] = (cut, blocks, hits)
    return out


# ---------------------------------------------------------------------
# 四、残留统计
# ---------------------------------------------------------------------
LEFTOVER = {
    "zcode": re.compile(r"zcode", re.I),
    "latex": re.compile(r"latex|tectonic|tikz", re.I),
    "playwright": re.compile(r"playwright", re.I),
    "chromium": re.compile(r"chromium", re.I),
    "pip/npm install": re.compile(r"pip3?\s+install|\bnpm\s+(i|install)\b|\bnpx\s", re.I),
    # 容器里的挂载点（ZCode 的技能在 /mnt/skills）：本工具的技能根目录是 FC_SKILLS_DIR。
    # 2026-11-30 复查时 docx/references/ooxml.md 漏了一处，前五项都查不到它
    "容器路径": re.compile(r"[/]mnt[/]|[/]opt[/]zcode"),
    # 命令行里设 PYTHONPATH：工具自带的嵌入式 Python 不读这个变量（2026-11-30
    # 实测），这种写法在它下面静默无效。脚本里用 sys.path.insert 才可靠
    "PYTHONPATH": re.compile(r"(?m)^\s*PYTHONPATH=\S+"),
}
NOTICE = "THIRD-PARTY-NOTICES.md"     # 声明文件：允许出现这些词

# 有意保留的 latex 一词：docx 技能里的「LaTeX 语法」说的是数学公式的记法
# （内部转成 Word 的公式对象），不是 LaTeX 排版路线。清掉它会让这份参考失真。
# 这四个文件里的每一处都已逐行看过，确认全是公式记法。
LATEX_FORMULA_NOTATION = {
    "docx/references/math-formulas.md", "docx/SKILL.md",
    "docx/routes/create.md", "docx/scenes/exam.md",
}


def leftovers():
    out = {}
    for p in _walk():
        rel = os.path.relpath(p, SKILLS).replace("\\", "/")
        if rel == NOTICE:
            continue
        text, _crlf = _read(p)
        if text is None:
            continue
        for name, rx in LEFTOVER.items():
            if name == "latex" and rel in LATEX_FORMULA_NOTATION:
                continue
            n = len(rx.findall(text))
            if n:
                out.setdefault(name, {})[rel] = n
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="只统计，不写盘")
    ap.add_argument("--report", action="store_true", help="只报残留，不做任何改动")
    a = ap.parse_args(argv)
    if not os.path.isdir(SKILLS):
        print("找不到 skills/ 目录：%s" % SKILLS)
        return 2
    if a.report:
        lo = leftovers()
        for name in LEFTOVER:
            files = lo.get(name, {})
            total = sum(files.values())
            print("%-16s %4d 处 / %d 个文件" % (name, total, len(files)))
            for rel, n in sorted(files.items(), key=lambda kv: -kv[1])[:12]:
                print("      %4d  %s" % (n, rel))
        return 0

    removed = []
    for rel in REMOVE:
        p = os.path.join(SKILLS, rel)
        if os.path.isfile(p):
            if not a.dry_run:
                os.remove(p)
            removed.append(rel)
    counts = []
    for p in _walk():
        if not p.lower().endswith(TEXT_EXT):
            continue
        # 声明文件记录的是规则表本身（「zcode-python → fc-python」这类），对它跑替换
        # 会把规则表改坏（2026-11-30 自审 E-8：重跑一遍后变成「fc-python → fc-python」）
        if os.path.basename(p) == NOTICE:
            continue
        text, crlf = _read(p)
        if text is None:
            continue
        new = text
        hit = []
        for rx, rep, label in RULES:
            new, n = re.subn(rx, lambda _m, rep=rep: rep, new)
            if n:
                hit.append((label, n))
        if new != text and not a.dry_run:
            _write(p, new, crlf)
        counts.extend(hit)
    written = []
    if not a.dry_run:
        for sk in ("docx", "pdf", "xlsx"):
            # 目标目录可能还没有（P3：重跑适配脚本时上游目录被清过）
            os.makedirs(os.path.join(SKILLS, sk, "env_setup"), exist_ok=True)
            p = os.path.join(SKILLS, sk, "env_setup", "env_check.sh")
            with open(p, "wb") as f:
                f.write(env_check_text(sk.upper()).encode("utf-8"))
            written.append("%s/env_setup/env_check.sh" % sk)
    else:
        written = ["%s/env_setup/env_check.sh（dry-run 未写）" % sk
                   for sk in ("docx", "pdf", "xlsx")]
    docs = rewrite_pdf_docs(dry_run=a.dry_run)
    agg = {}
    for label, n in counts:
        agg[label] = agg.get(label, 0) + n
    print("删除 %d 个文件：" % len(removed))
    for rel in removed:
        print("   - " + rel)
    print("替换（按规则）：")
    for _rx, _rep, label in RULES:
        if agg.get(label):
            print("   %-40s %4d" % (label, agg[label]))
    print("重写检测脚本：" + "、".join(written))
    if docs:
        print("pdf 文档（删小节 / 删 LaTeX 代码块 / 术语替换）：")
        for rel in sorted(docs):
            c, b, h = docs[rel]
            print("   %-44s %d / %d / %d" % (rel, c, b, h))
    if not a.dry_run:
        print("\n替换后的残留（声明文件不计）：")
        lo = leftovers()
        for name in LEFTOVER:
            files = lo.get(name, {})
            print("   %-16s %4d 处 / %d 个文件" % (name, sum(files.values()), len(files)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
