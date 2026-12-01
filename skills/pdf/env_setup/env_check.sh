#!/usr/bin/env bash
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
QUIET=false; [ "${1:-}" = "--quiet" ] && QUIET=true
FAIL=0
check() { local desc="$1"; shift; if ! "$@" &>/dev/null; then $QUIET || echo "MISSING: $desc"; FAIL=1; fi; }
optional() { local desc="$1"; shift; if ! "$@" &>/dev/null; then $QUIET || echo "optional MISSING: $desc"; fi; }
# 统一入口报告受管故障和系统回退；无可用程序时给安装指引，由用户决定。
required_on_demand() {
    local result
    if result=$("$PY" "$1" check 2>&1); then
        $QUIET || echo "on-demand OK: LibreOffice — $result"
    else
        $QUIET || echo "$result"
    fi
}
# 中文正文要一种可嵌入的黑体或宋体。有 fc-list 的系统按语言查；Windows 没有
# fc-list（上游脚本因此整段跳过），改看系统字体目录里有没有常见的中文字体文件。
check_cjk_font() {
    local f
    if command -v fc-list &>/dev/null; then
        fc-list :lang=zh 2>/dev/null | grep -qi "noto\|simhei\|simsun\|songti\|heiti\|wenquanyi\|yahei\|kai" \
            || { $QUIET || echo "MISSING: CJK fonts"; return 1; }
        return 0
    fi
    for f in simhei.ttf msyh.ttc msyh.ttf simsun.ttc simkai.ttf; do
        [ -e "$FONT_DIR/$f" ] && return 0
    done
    $QUIET || echo "MISSING: CJK fonts（$FONT_DIR 里没有 simhei / msyh / simsun / simkai）"
    return 1
}

_ENV_CHECK_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"

case "$(uname -s)" in
    Darwin*) FONT_DIR="${HOME}/Library/Fonts" ;;
    MINGW*|MSYS*|CYGWIN*) FONT_DIR="${WINDIR:-C:\\Windows}\\Fonts" ;;   # Windows（Git Bash）
    *) FONT_DIR="/usr/share/fonts" ;;
esac
export FONT_DIR

PY="$(command -v fc-python 2>/dev/null)" || PY=""
if [ -z "$PY" ]; then
    echo "MISSING: 文档运行时（fc-python）不在 PATH 上。"
    echo "        它随前端控制台提供：源码形态下到「设置 → 外部依赖安装」制作；"
    echo "        安装包形态下缺了说明安装包不完整，请用户重新安装前端控制台"
    return 1 2>/dev/null || exit 1
fi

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
# ── ON-DEMAND but NOT substitutable: Office→PDF (LibreOffice/soffice) ──
# 启动器是各技能共享的，在 <FC_SKILLS_DIR>/_shared 下。没有 FC_SKILLS_DIR
# （不是在工具的 AI 会话里运行）时按仓库源目录的布局找。
FC_SHARED="${FC_SKILLS_DIR:-$(cd "$_ENV_CHECK_DIR/../.." && pwd)}/_shared"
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
